import hashlib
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

    def _signed_get(self, path: str, params: dict) -> dict:
        """GET firmado contra el host de futuros.

        No se reutiliza `BitunixClient.sign_request` a propósito: esa función
        arma la cadena a firmar con `urlencode` (`marginCoin=USDT`), y la API
        de futuros espera las claves y valores CONCATENADOS sin separadores
        (`marginCoinUSDT`). Con el formato de `urlencode` la firma no valida.
        El resto del esquema sí es idéntico: dos SHA-256 encadenados sobre
        `nonce + timestamp + api_key + query` y luego con el secreto."""
        timestamp = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        query = "".join(f"{k}{v}" for k, v in sorted(params.items()))
        digest = hashlib.sha256(f"{nonce}{timestamp}{self.client.api_key}{query}".encode()).hexdigest()
        sign = hashlib.sha256((digest + self.client.api_secret).encode()).hexdigest()

        response = requests.get(
            f"{_FUTURES_BASE_URL}{path}",
            params=params,
            headers={
                "api-key": self.client.api_key,
                "timestamp": timestamp,
                "nonce": nonce,
                "sign": sign,
                "language": "en-US",
            },
            timeout=20,
        )
        response.raise_for_status()
        return response.json()
