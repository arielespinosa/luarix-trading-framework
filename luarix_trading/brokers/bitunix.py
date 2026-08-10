import logging

from bitunix import BitunixClient

from luarix_trading.brokers.account_data.bitunix import BitunixAccountDataProvider
from luarix_trading.brokers.base import Broker
from luarix_trading.brokers.bitunix_response import BitunixApiError, unwrap
from luarix_trading.brokers.market_data.bitunix import BitunixMarketDataProvider
from luarix_trading.core.models.orders import Fill, OrderAck, OrderRequest, OrderStatus, OrderType
from luarix_trading.core.models.signals import Side

logger = logging.getLogger(__name__)


class BitunixBroker(Broker):
    # Bitunix NO tiene OCO: `place_oco_order` levanta NotImplementedError más
    # abajo (su API no expone el endpoint, y el paquete `bitunix` de PyPI es
    # solo spot). Con `supports_oco = False` el motor deja de intentarlo y
    # gestiona TP+SL como dos órdenes normales, cancelando él mismo la
    # hermana cuando una llena -- ver `workflows/execution/position_manager.py`
    # y `execution_report_bridge._resolve_order_mode`. Antes de este flag un
    # `order_mode="oco"` contra Bitunix reventaba justo en el fill, con la
    # posición abierta y sin proteger.
    #
    # `supports_independent_orders = True`: ese camino solo necesita
    # `place_order()`/`cancel_order()`, y los dos funcionan ahora que
    # `cancel_order` construye un `OrderAck` con los campos que la clase
    # realmente tiene (antes pasaba `order_id=`/`quantity=`, que no existen,
    # y reventaba con TypeError en la primera cancelación real).
    supports_independent_orders = True
    supports_oco = False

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
            # TP/SL adjuntos a la propia entrada, y `reduce_only` para que una
            # salida se marque `tradeSide="CLOSE"` en modo HEDGE. Sin lo
            # segundo, el take-profit de un largo abría un corto real -- ver
            # `BitunixFuturesClient.place_order` y `docs/plans/bugs.md`.
            tp_price=order.tp_price,
            sl_price=order.sl_price,
            reduce_only=order.reduce_only,
        )
        order_id = str(data.get("orderId", "")) if isinstance(data, dict) else ""
        if not order_id:
            raise BitunixApiError(f"Bitunix aceptó la orden de futuros pero no devolvió `orderId`: {data!r}")
        return self._ack(order_id, order, data), []

    def cancel_order(self, symbol: str, order_id: str, market: str = "spot") -> OrderAck:
        """Cancela UNA orden. `market="futures"` va por el cliente de
        derivados -- el paquete `bitunix` es solo spot, así que cancelar el
        TP/SL de una posición de futuros por la vía de spot no encontraba
        nada y devolvía un OK falso.

        `OrderAck` con los campos que la clase REALMENTE tiene: antes se
        construía con `order_id=`/`quantity=`, que no existen (`exchange_order_id`
        sí), así que la primera cancelación real reventaba con
        `TypeError: unexpected keyword argument 'order_id'`. Nadie lo notó
        porque hasta ahora el motor solo cancelaba contra el PaperBroker."""
        if market == "futures":
            raw = self.account_data_provider.futures.cancel_orders(symbol, [str(order_id)])
        else:
            raw = self.client.cancel_orders([{"orderId": order_id, "symbol": symbol}])
        return OrderAck(
            exchange_order_id=str(order_id), symbol=symbol, status=OrderStatus.CANCELED,
            raw=raw if isinstance(raw, dict) else {},
        )

    #-- Los estados que Bitunix devuelve en `get_order_detail`, traducidos a
    #-- los nuestros (que son los de Binance, ver `app/core/models/orders.py`).
    #-- `PART_FILLED` es el mismo concepto que `PARTIALLY_FILLED` con otro
    #-- nombre; `INIT` ("en preparación") todavía no llegó al libro, así que
    #-- para el motor es indistinguible de NEW: sigue viva y no llenó.
    _FUTURES_STATUS = {
        "INIT": OrderStatus.NEW,
        "NEW": OrderStatus.NEW,
        "PART_FILLED": OrderStatus.PARTIALLY_FILLED,
        "PARTIALLY_FILLED": OrderStatus.PARTIALLY_FILLED,
        "FILLED": OrderStatus.FILLED,
        "CANCELED": OrderStatus.CANCELED,
        "CANCELLED": OrderStatus.CANCELED,
        "REJECTED": OrderStatus.REJECTED,
    }

    def get_order_status(self, symbol: str, order_id: str, market: str = "spot") -> OrderStatus:
        """El estado real de una orden en el exchange.

        Lo necesita `workflows/execution/order_tracker.py`: Bitunix no tiene
        stream de datos de usuario, así que la única forma de saber qué pasó
        con una entrada es preguntarlo.

        En futuros se pregunta por `get_order_detail`, que responde por la
        orden concreta esté viva o cerrada. ANTES se miraba la lista de
        PENDIENTES y se daba por LLENADA toda orden que no apareciera en
        ella. Esa inferencia es falsa y hacía daño real: una orden cancelada
        a mano en la app de Bitunix también desaparece de los pendientes, así
        que el tracker la marcaba FILLED, abría un `Trade` en ACTIVE por una
        posición que nunca existió, y a partir de ahí la orden ya no estaba en
        un estado "vivo" -- ninguna reconciliación posterior volvía a mirarla.
        Ocurrió con tres cortos de LTCUSDT (ids 2082878949264547840,
        2082879103115870208, 2082880194939265024), ver `docs/plans/bugs.md`.

        Una orden que el exchange dice no conocer devuelve NEW, no FILLED: la
        ignorancia no es un fill. El coste de equivocarse hacia NEW es que el
        tracker vuelve a preguntar en la siguiente pasada; el de equivocarse
        hacia FILLED es colocar un TP/SL real contra una posición inexistente
        (el `10002 Parameter error` que ya está documentado)."""
        if market == "futures":
            detalle = self.account_data_provider.futures.order_detail(order_id)
            crudo = str(detalle.get("status") or "").upper()
            estado = self._FUTURES_STATUS.get(crudo)
            if estado is not None:
                return estado
            logger.warning(
                "Bitunix no dio un estado reconocible para la orden de futuros %s (%s): status=%r, "
                "cuerpo=%r. Se la trata como VIVA -- se volverá a preguntar.",
                order_id, symbol, crudo or None, detalle,
            )
            return OrderStatus.NEW

        raw = self.client.query_matching_orders(order_id=order_id, symbol=symbol)
        # `on_null={}`: "no encontré esa orden" es una respuesta legítima. Un
        # RECHAZO (code de error) sí levanta.
        data = unwrap(raw, "la consulta del estado de la orden", on_null={})
        if not data:
            # ⚠ MISMA INFERENCIA FALSA que se acaba de quitar de futuros: "no
            # la encuentro" NO es "llenó". Se deja como estaba a propósito, sin
            # verificar: a diferencia de futuros, no hay aquí un endpoint de
            # detalle de orden comprobado contra la API real con el que
            # sustituirla, y cambiarla a ciegas a NEW dejaría los fills de spot
            # sin detectar nunca (y por tanto sin TP/SL). Anotado en
            # `docs/plans/bugs.md` como pendiente: hace falta confirmar qué
            # devuelve `query_matching_orders` para una orden NEW y para una
            # CANCELED antes de tocarlo. Si usas Bitunix SPOT, este camino
            # puede marcar como llenada una orden que cancelaste a mano.
            logger.warning(
                "Bitunix spot no devolvió datos para la orden %s (%s) -- se asume LLENADA por la vía "
                "antigua. Ver docs/plans/bugs.md: esta inferencia no es fiable.",
                order_id, symbol,
            )
            return OrderStatus.FILLED
        try:
            return OrderStatus(str(data.get("status", "NEW")).upper())
        except ValueError:
            # Un estado que no está en nuestro enum (Bitunix tiene los suyos):
            # tratarlo como "sigue viva" es lo conservador -- no se coloca un
            # TP/SL por un fill que quizá no ocurrió.
            return OrderStatus.NEW

    def update_order(self, symbol: str, order_id: str) -> OrderAck:
        raw = self.client.query_matching_orders(order_id=order_id, symbol=symbol)
        data = unwrap(raw, "la consulta del estado de la orden", on_null={})
        try:
            status = OrderStatus(str(data.get("status", "NEW")).upper())
        except ValueError:
            status = OrderStatus.NEW
        return OrderAck(exchange_order_id=str(order_id), symbol=symbol, status=status,
                        raw=data if isinstance(data, dict) else {})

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
