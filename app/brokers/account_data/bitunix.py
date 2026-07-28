import hashlib
import json
import time
import uuid

import requests
from bitunix import BitunixClient

from app.brokers.account_data.base import AccountDataProvider
from app.brokers.bitunix_response import BitunixApiError, unwrap

# El paquete `bitunix` es SOLO spot: todos sus endpoints cuelgan de
# `/api/spot/v1/...` y no expone nada de futuros. La cuenta de futuros vive
# en otro host y otra ruta, con el MISMO esquema de firma (doble SHA-256),
# así que se implementa acá con `requests` en vez de añadir una dependencia.
_FUTURES_BASE_URL = "https://fapi.bitunix.com"
_FUTURES_ACCOUNT = "/api/v1/futures/account"
_FUTURES_PENDING_ORDERS = "/api/v1/futures/trade/get_pending_orders"
_FUTURES_CANCEL_ORDERS = "/api/v1/futures/trade/cancel_orders"

# La cuenta de futuros se consulta por moneda de margen, de una en una (a
# diferencia de spot, que devuelve todas). USDT es la única realista hoy.
DEFAULT_MARGIN_COIN = "USDT"


class BitunixAccountDataProvider(AccountDataProvider):

    def __init__(self, client: BitunixClient):
        self.client = client

    def get_balance(self, market: str = "spot") -> dict[str, float]:
        if market == "futures":
            return self._futures_balance()
        return self._spot_balance()

    def _spot_balance(self) -> dict[str, float]:
        # `/api/spot/v1/user/account` devuelve
        # `[{"coin": "USDT", "balance": "0.0", "balanceLocked": "0"}, ...]`.
        # Antes esto leía `item["asset"]` / `item["available"]`, claves que
        # esa respuesta NO tiene: el `if "asset" in item` descartaba
        # silenciosamente los 24 activos y `get_balance()` devolvía `{}`
        # SIEMPRE, incluso con la llamada respondiendo `code: 0 Success`.
        # Ningún error, ningún log -- simplemente una cuenta que parecía
        # vacía.
        data = unwrap(self.client.get_account_balance(), "la consulta de balance spot", on_null=[])
        return {item["coin"]: float(item.get("balance") or 0) for item in data if "coin" in item}

    def _futures_balance(self, margin_coin: str = DEFAULT_MARGIN_COIN) -> dict[str, float]:
        """Saldo DISPONIBLE de la cuenta de futuros.

        La respuesta trae además `frozen`, `margin` (bloqueado en posiciones
        abiertas), `crossUnrealizedPNL` y `bonus`. Se devuelve `available`
        porque es lo que responde a la pregunta que hace un grafo antes de
        entrar -- "¿tengo con qué abrir?" -- y porque es lo único
        equiparable al saldo disponible de spot y de Binance."""
        raw = self._signed_get(_FUTURES_ACCOUNT, {"marginCoin": margin_coin})
        data = unwrap(raw, "la consulta de balance de futuros")
        if not isinstance(data, dict):
            raise BitunixApiError(f"Bitunix devolvió un balance de futuros con forma inesperada: {data!r}")
        return {data.get("marginCoin", margin_coin): float(data.get("available") or 0)}

    # ── Órdenes pendientes ──────────────────────────────────────────────

    def get_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[dict]:
        if market == "futures":
            return self._futures_open_orders(symbol)
        return self._spot_open_orders(symbol)

    def _futures_open_orders(self, symbol: str | None) -> list[dict]:
        # Verificado contra la cuenta real: sin `symbol` devuelve TODOS los
        # pares (`{"code":0,"data":{"total":"0","orderList":[]}}`), con
        # `symbol` filtra el exchange por nosotros.
        params = {"symbol": symbol} if symbol else {}
        data = unwrap(self._signed_get(_FUTURES_PENDING_ORDERS, params),
                      "la consulta de órdenes pendientes de futuros", on_null={})
        return list(data.get("orderList") or []) if isinstance(data, dict) else list(data or [])

    def _spot_open_orders(self, symbol: str | None) -> list[dict]:
        """OJO: `/api/spot/v1/order/pending/list` EXIGE un símbolo -- no
        existe un "dame todas las pendientes de la cuenta" en el spot de
        Bitunix, a diferencia de futuros. Sin `symbol` no se puede responder
        y se dice en voz alta en vez de devolver una lista vacía que
        parecería "no tienes órdenes"."""
        if not symbol:
            raise BitunixApiError(
                "El spot de Bitunix no permite listar las órdenes pendientes de toda la cuenta: "
                "su endpoint exige un símbolo. Configura el símbolo en el nodo, o usa el mercado "
                "de futuros, que sí lista todos los pares de una vez."
            )
        data = unwrap(self.client.query_current_orders(symbol),
                      "la consulta de órdenes pendientes spot", on_null=[])
        return list(data or [])

    # ── Cancelación ─────────────────────────────────────────────────────

    def cancel_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[str]:
        """Cancela las órdenes pendientes y devuelve los ids cancelados.

        Se listan primero y se cancelan por id -- ninguno de los dos mercados
        de Bitunix ofrece un "cancel all" de cuenta completa, así que el
        listado previo es obligatorio de todos modos y además deja el
        registro exacto de qué se tocó."""
        orders = self.get_open_orders(market, symbol)
        if not orders:
            return []

        if market == "futures":
            ids = [str(o.get("orderId")) for o in orders if o.get("orderId")]
            by_symbol: dict[str, list[str]] = {}
            for order in orders:
                if order.get("orderId"):
                    by_symbol.setdefault(order.get("symbol") or symbol or "", []).append(str(order["orderId"]))
            for sym, order_ids in by_symbol.items():
                self._signed_post(_FUTURES_CANCEL_ORDERS, {
                    "symbol": sym,
                    "orderList": [{"orderId": order_id} for order_id in order_ids],
                })
            return ids

        ids = [str(o.get("orderId")) for o in orders if o.get("orderId")]
        if ids:
            unwrap(
                self.client.cancel_orders([{"orderId": order_id, "symbol": symbol} for order_id in ids]),
                "la cancelación de órdenes spot", on_null={},
            )
        return ids

    # ── Transporte firmado (host de futuros) ────────────────────────────

    def _signature(self, timestamp: str, nonce: str, payload: str) -> str:
        """Dos SHA-256 encadenados: primero sobre
        `nonce + timestamp + api_key + payload`, y el resultado otra vez con
        el secreto concatenado.

        No se reutiliza `BitunixClient.sign_request` a propósito: esa función
        arma la cadena con `urlencode` (`marginCoin=USDT`), y la API de
        futuros espera las claves y valores CONCATENADOS sin separadores
        (`marginCoinUSDT`). Con el formato de `urlencode` la firma no valida."""
        digest = hashlib.sha256(f"{nonce}{timestamp}{self.client.api_key}{payload}".encode()).hexdigest()
        return hashlib.sha256((digest + self.client.api_secret).encode()).hexdigest()

    def _headers(self, timestamp: str, nonce: str, sign: str) -> dict:
        return {
            "api-key": self.client.api_key,
            "timestamp": timestamp,
            "nonce": nonce,
            "sign": sign,
            "language": "en-US",
        }

    def _signed_get(self, path: str, params: dict) -> dict:
        timestamp = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        query = "".join(f"{k}{v}" for k, v in sorted(params.items()))
        response = requests.get(
            f"{_FUTURES_BASE_URL}{path}",
            params=params,
            headers=self._headers(timestamp, nonce, self._signature(timestamp, nonce, query)),
            timeout=20,
        )
        response.raise_for_status()
        return response.json()

    def _signed_post(self, path: str, body: dict) -> dict:
        # En POST se firma el cuerpo JSON tal cual viaja, no las claves
        # ordenadas -- por eso se serializa UNA vez y se manda ese mismo
        # texto como `data`, sin dejar que `requests` lo vuelva a generar.
        timestamp = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        payload = json.dumps(body, separators=(",", ":"))
        headers = self._headers(timestamp, nonce, self._signature(timestamp, nonce, payload))
        headers["Content-Type"] = "application/json"
        response = requests.post(f"{_FUTURES_BASE_URL}{path}", data=payload, headers=headers, timeout=20)
        response.raise_for_status()
        return unwrap(response.json(), f"la petición a {path}", on_null={})
