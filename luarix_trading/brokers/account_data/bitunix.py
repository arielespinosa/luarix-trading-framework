from bitunix import BitunixClient

from luarix_trading.brokers.account_data.base import AccountDataProvider
from luarix_trading.brokers.bitunix_futures import DEFAULT_MARGIN_COIN, BitunixFuturesClient
from luarix_trading.brokers.bitunix_response import BitunixApiError, unwrap


class BitunixAccountDataProvider(AccountDataProvider):

    def __init__(self, client: BitunixClient, futures: BitunixFuturesClient | None = None):
        self.client = client
        # El paquete `bitunix` es solo spot; los futuros van por su propio
        # cliente (ver app/brokers/bitunix_futures.py).
        self.futures = futures or BitunixFuturesClient(client.api_key, client.api_secret)

    # ── Balance ─────────────────────────────────────────────────────────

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
        data = unwrap(self.client.get_account_balance(), "la consulta de balance spot", on_null=[])
        return {item["coin"]: float(item.get("balance") or 0) for item in data if "coin" in item}

    def _futures_balance(self, margin_coin: str = DEFAULT_MARGIN_COIN) -> dict[str, float]:
        """Saldo DISPONIBLE de la cuenta de futuros.

        La respuesta trae además `frozen`, `margin` (bloqueado en posiciones
        abiertas), `crossUnrealizedPNL` y `bonus`. Se devuelve `available`
        porque es lo que responde a la pregunta que hace un grafo antes de
        entrar -- "¿tengo con qué abrir?" -- y porque es lo único
        equiparable al saldo disponible de spot y de Binance."""
        data = self.futures.account(margin_coin)
        if not isinstance(data, dict):
            raise BitunixApiError(f"Bitunix devolvió un balance de futuros con forma inesperada: {data!r}")
        return {data.get("marginCoin", margin_coin): float(data.get("available") or 0)}

    # ── Órdenes pendientes ──────────────────────────────────────────────

    def get_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[dict]:
        if market == "futures":
            # Verificado contra la cuenta real: sin `symbol` devuelve todos
            # los pares; con `symbol` filtra el exchange por nosotros.
            return self.futures.pending_orders(symbol)
        return self._spot_open_orders(symbol)

    def _spot_open_orders(self, symbol: str | None) -> list[dict]:
        """OJO: `/api/spot/v1/order/pending/list` EXIGE un símbolo -- no
        existe un "dame todas las pendientes de la cuenta" en el spot de
        Bitunix, a diferencia de futuros. Sin `symbol` no se puede responder
        y se dice en voz alta en vez de devolver una lista vacía que
        parecería "no tienes órdenes"."""
        if not symbol:
            raise BitunixApiError(
                "El spot de Bitunix no permite listar las órdenes pendientes de toda la cuenta: "
                "su endpoint exige un símbolo."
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

        por_simbolo: dict[str, list[str]] = {}
        for order in orders:
            order_id = order.get("orderId")
            if order_id:
                por_simbolo.setdefault(order.get("symbol") or symbol or "", []).append(str(order_id))

        for sym, order_ids in por_simbolo.items():
            if market == "futures":
                self.futures.cancel_orders(sym, order_ids)
            else:
                unwrap(
                    self.client.cancel_orders([{"orderId": oid, "symbol": sym} for oid in order_ids]),
                    "la cancelación de órdenes spot", on_null={},
                )
        return [oid for ids in por_simbolo.values() for oid in ids]
