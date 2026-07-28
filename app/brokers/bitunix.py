from bitunix import BitunixClient

from app.brokers.account_data.bitunix import BitunixAccountDataProvider
from app.brokers.base import Broker
from app.brokers.bitunix_response import BitunixApiError, unwrap
from app.brokers.market_data.bitunix import BitunixMarketDataProvider
from app.core.models.orders import Fill, OrderAck, OrderRequest, OrderStatus, OrderType
from app.core.models.signals import Side


class BitunixBroker(Broker):
    # supports_independent_orders queda en el default False heredado de
    # Broker -- Bitunix no tiene soporte de stop-order todavía (sin entrada
    # en su _TYPE_MAP más abajo) y cancel_order()/update_order() tienen bugs
    # confirmados (construyen OrderAck con kwargs que no existen). Decisión
    # explícita: no se arregla como parte del trabajo de órdenes
    # independientes -- ver el plan de "Trade: Entry+TP+SL".

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        trading_mode: str = "paper",
        allow_live_trading: bool = False,
    ):
        self.api_key = api_key
        self.api_secret = api_secret
        self.trading_mode = trading_mode
        self.allow_live_trading = allow_live_trading
        self.client = BitunixClient(api_key, api_secret)
        self.market_data_provider = BitunixMarketDataProvider(api_key, api_secret)
        self.account_data_provider = BitunixAccountDataProvider(self.client)

    def connect(self) -> None:
        pass

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        return self.market_data_provider.get_order_book(symbol, limit)

    def get_balance(self, market: str = "spot") -> dict[str, float]:
        return self.account_data_provider.get_balance(market)

    def get_ticker(self, symbol: str) -> float:
        return self.market_data_provider.get_last_price(symbol)

    _SIDE_MAP = {Side.BUY: 1, Side.SELL: 2}
    _TYPE_MAP = {OrderType.MARKET: 1, OrderType.LIMIT: 2}

    def place_order(self, order: OrderRequest) -> tuple[OrderAck, list[Fill]]:
        if order.market == "futures":
            return self._place_futures_order(order)

        side = self._SIDE_MAP.get(order.side, 2)
        order_type = self._TYPE_MAP.get(order.order_type, 1)
        volume = str(order.quantity)
        price = str(order.price) if order.price else "0"

        raw = self.client.place_order(side=side, order_type=order_type, volume=volume, price=price, symbol=order.symbol)
        # SIN `on_null`: si Bitunix rechaza la orden, esto tiene que reventar.
        # Antes era `raw.get("data", {})`, que ante un `"data": null` dejaba
        # `data` en `None`... y `None.get("orderId")` habría explotado igual,
        # pero de haber devuelto `{}` el resultado era peor: un `OrderAck` con
        # `order_id=""` y `status=NEW`, o sea una orden FANTASMA que el motor
        # daba por colocada y a la que luego colgaría su SL/TP.
        data = unwrap(raw, "la colocación de la orden")
        order_id = str(data.get("orderId", ""))
        if not order_id:
            raise BitunixApiError(f"Bitunix aceptó la orden pero no devolvió `orderId`: {data!r}")
        return self._ack(order_id, order, data), []

    @staticmethod
    def _ack(order_id: str, order: OrderRequest, raw: dict) -> OrderAck:
        """`OrderAck` con los campos que la clase REALMENTE tiene.

        Todos los constructores de este broker pasaban `order_id=` y
        `quantity=`, que no existen en `OrderAck` (sus campos son
        `exchange_order_id`, `client_order_id`, `symbol`, `side`, `status`,
        `oco_list_id`, `raw`). O sea que `place_order` reventaba con
        `TypeError: unexpected keyword argument 'order_id'` en cuanto se
        llamaba de verdad -- y como nadie lo llamaba (el motor colocaba
        siempre contra el PaperBroker), el bug llevaba ahí desde que se
        escribió. Está anotado en el comentario de cabecera de la clase para
        `cancel_order`/`update_order`, que siguen igual."""
        return OrderAck(
            exchange_order_id=order_id,
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            status=OrderStatus.NEW,
            raw=raw if isinstance(raw, dict) else {},
        )

    def _place_futures_order(self, order: OrderRequest) -> tuple[OrderAck, list[Fill]]:
        """Orden en el mercado de derivados.

        El paquete `bitunix` no lo cubre (es solo spot), así que va por
        `BitunixFuturesClient`. Los nombres de campo (`qty`, `side`,
        `orderType`, `effect`, `tradeSide`) están verificados contra la API
        real con un símbolo inválido, que la rechaza DESPUÉS de validar el
        cuerpo -- así se confirmaron sin colocar nada.

        ⚠ Modo COBERTURA: si la cuenta está en HEDGE (`positionMode`), una
        venta NO reduce un largo abierto -- abre una posición corta
        independiente que convive con él. El neteo automático solo ocurre en
        ONE_WAY. `BitunixFuturesClient.place_order` consulta el modo real de
        la cuenta y manda `tradeSide` solo cuando hace falta."""
        data = self.account_data_provider.futures.place_order(
            symbol=order.symbol,
            side=order.side.value,
            quantity=order.quantity,
            price=order.price,
            order_type=order.order_type.value,
        )
        order_id = str(data.get("orderId", "")) if isinstance(data, dict) else ""
        if not order_id:
            raise BitunixApiError(f"Bitunix aceptó la orden de futuros pero no devolvió `orderId`: {data!r}")
        return self._ack(order_id, order, data), []

    def cancel_order(self, symbol: str, order_id: str) -> OrderAck:
        raw = self.client.cancel_orders([{"orderId": order_id, "symbol": symbol}])
        return OrderAck(order_id=order_id, symbol=symbol, status=OrderStatus.CANCELED, side=Side.BUY, quantity=0.0)

    def update_order(self, symbol: str, order_id: str) -> OrderAck:
        raw = self.client.query_matching_orders(order_id=order_id, symbol=symbol)
        # `on_null={}`: "no encontré esa orden" es una respuesta legítima y
        # cae al estado NEW de siempre. Un RECHAZO (code de error) sí levanta.
        data = unwrap(raw, "la consulta del estado de la orden", on_null={})
        status = OrderStatus(data.get("status", "NEW"))
        return OrderAck(order_id=order_id, symbol=symbol, status=status, side=Side.BUY, quantity=float(data.get("volume", 0)))

    def list_active(self) -> list:
        return []

    def place_oco_order(self, symbol, side, quantity, take_profit_price, stop_price, stop_limit_price):
        raise NotImplementedError("Bitunix OCO orders not yet implemented")

    def cancel_oco(self, symbol, oco_list_id):
        raise NotImplementedError("Bitunix OCO cancel not yet implemented")

    def update_oco(self, entry, new_tp, new_sl, new_sl_limit):
        raise NotImplementedError("Bitunix OCO update not yet implemented")

    def get_positions(self) -> dict:
        return {}
