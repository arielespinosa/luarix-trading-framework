"""Cliente de la API de FUTUROS de Bitunix.

El paquete `bitunix` de PyPI es SOLO spot: todos sus endpoints cuelgan de
`/api/spot/v1/...` y no expone nada de derivados. La cuenta de futuros vive
en otro host (`fapi.bitunix.com`) con el MISMO esquema de firma, así que se
implementa aquí con `requests` en vez de añadir una dependencia.

Firma verificada contra la cuenta real: dos SHA-256 encadenados, primero
sobre `nonce + timestamp + api_key + payload` y el resultado otra vez con el
secreto concatenado. En GET el payload son las claves y valores ORDENADOS y
CONCATENADOS sin separadores (`marginCoinUSDT`, no `marginCoin=USDT` -- con
el formato de `urlencode` que usa `BitunixClient.sign_request` la firma no
valida). En POST es el cuerpo JSON tal cual viaja.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid

import requests

from app.brokers.bitunix_response import unwrap

BASE_URL = "https://fapi.bitunix.com"

ACCOUNT = "/api/v1/futures/account"
PENDING_ORDERS = "/api/v1/futures/trade/get_pending_orders"
CANCEL_ORDERS = "/api/v1/futures/trade/cancel_orders"
PLACE_ORDER = "/api/v1/futures/trade/place_order"
PENDING_POSITIONS = "/api/v1/futures/position/get_pending_positions"

# La cuenta de futuros se consulta por moneda de margen, de una en una (a
# diferencia de spot, que devuelve todas). USDT es la única realista hoy.
DEFAULT_MARGIN_COIN = "USDT"


class BitunixFuturesClient:

    def __init__(self, api_key: str, api_secret: str, timeout: int = 20):
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout
        self._position_mode: str | None = None

    # ── Transporte firmado ──────────────────────────────────────────────

    def _signature(self, timestamp: str, nonce: str, payload: str) -> str:
        digest = hashlib.sha256(f"{nonce}{timestamp}{self.api_key}{payload}".encode()).hexdigest()
        return hashlib.sha256((digest + self.api_secret).encode()).hexdigest()

    def _headers(self, timestamp: str, nonce: str, sign: str) -> dict:
        return {
            "api-key": self.api_key,
            "timestamp": timestamp,
            "nonce": nonce,
            "sign": sign,
            "language": "en-US",
        }

    def get(self, path: str, params: dict | None = None, *, action: str, on_null=None):
        params = params or {}
        timestamp = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        query = "".join(f"{k}{v}" for k, v in sorted(params.items()))
        response = requests.get(
            f"{BASE_URL}{path}", params=params,
            headers=self._headers(timestamp, nonce, self._signature(timestamp, nonce, query)),
            timeout=self.timeout,
        )
        response.raise_for_status()
        if on_null is None:
            return unwrap(response.json(), action)
        return unwrap(response.json(), action, on_null=on_null)

    def post(self, path: str, body: dict, *, action: str, on_null=None):
        timestamp = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        # Se serializa UNA vez y se manda ese mismo texto como `data`: la
        # firma es sobre el cuerpo tal cual viaja, así que no se puede dejar
        # que `requests` lo vuelva a generar con otro espaciado.
        payload = json.dumps(body, separators=(",", ":"))
        headers = self._headers(timestamp, nonce, self._signature(timestamp, nonce, payload))
        headers["Content-Type"] = "application/json"
        response = requests.post(f"{BASE_URL}{path}", data=payload, headers=headers, timeout=self.timeout)
        response.raise_for_status()
        if on_null is None:
            return unwrap(response.json(), action)
        return unwrap(response.json(), action, on_null=on_null)

    # ── Cuenta ──────────────────────────────────────────────────────────

    def account(self, margin_coin: str = DEFAULT_MARGIN_COIN) -> dict:
        return self.get(ACCOUNT, {"marginCoin": margin_coin}, action="la consulta de balance de futuros")

    def position_mode(self, margin_coin: str = DEFAULT_MARGIN_COIN) -> str:
        """`"HEDGE"` o `"ONE_WAY"`, cacheado por instancia.

        Decide si una orden lleva `tradeSide`. En ONE_WAY el exchange netea
        solo -- una venta contra un largo abierto lo reduce. En HEDGE NO:
        abre una posición corta independiente que convive con la larga, y
        cada orden debe declarar si abre o cierra."""
        if self._position_mode is None:
            self._position_mode = str(self.account(margin_coin).get("positionMode") or "ONE_WAY").upper()
        return self._position_mode

    # ── Órdenes ─────────────────────────────────────────────────────────

    def pending_orders(self, symbol: str | None = None) -> list[dict]:
        params = {"symbol": symbol} if symbol else {}
        data = self.get(PENDING_ORDERS, params, action="la consulta de órdenes pendientes de futuros", on_null={})
        return list(data.get("orderList") or []) if isinstance(data, dict) else list(data or [])

    def cancel_orders(self, symbol: str, order_ids: list[str]) -> dict:
        return self.post(
            CANCEL_ORDERS,
            {"symbol": symbol, "orderList": [{"orderId": order_id} for order_id in order_ids]},
            action="la cancelación de órdenes de futuros", on_null={},
        )

    def place_order(self, *, symbol: str, side: str, quantity: float,
                    price: float | None, order_type: str, margin_coin: str = DEFAULT_MARGIN_COIN) -> dict:
        body = {
            "symbol": symbol,
            "qty": str(quantity),
            "side": side,                 # BUY / SELL
            "orderType": order_type,      # LIMIT / MARKET
        }
        if price is not None:
            body["price"] = str(price)
        if order_type == "LIMIT":
            body["effect"] = "GTC"
        if self.position_mode(margin_coin) == "HEDGE":
            # En modo cobertura cada orden declara si abre o cierra. Se envía
            # siempre OPEN: cerrar exige además el `positionId` concreto, y
            # eso es una operación distinta (la salida la gestionan el
            # take-profit / stop-loss, no el nodo de entrada).
            body["tradeSide"] = "OPEN"
        return self.post(PLACE_ORDER, body, action="la colocación de la orden de futuros")
