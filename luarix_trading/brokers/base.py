from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Callable

from luarix_trading.brokers.account_data.base import AccountDataProvider
from luarix_trading.brokers.market_data.provider import MarketDataProvider
from luarix_trading.core.models.market import Candle
from luarix_trading.core.models.orders import Entry, Fill, OrderAck, OrderRequest, OrderStatus
from luarix_trading.core.models.signals import Side

class Broker(ABC):
    """
    Abstract base class for implementing a broker interface.
    Brokers are responsible for handling connections, managing orders, and retrieving market data.
    """
    on_kline: Callable
    on_execution_report: Callable
    market_data_provider: MarketDataProvider
    account_data_provider: AccountDataProvider

    # Capability flag, not abstract -- same pattern as on_order_status_change/
    # on_candle/load_csv below (concrete no-op defaults a subclass may
    # override, not a hard ABC contract). True means this broker's
    # place_order()/cancel_order() can be used to open/close an independent
    # Entry+TP+SL Trade (see workflows/execution/position_manager.py) instead
    # of the OCO-only place_oco_order()/cancel_oco()/update_oco() path.
    # Mirrored (not derived at runtime) onto the Django brokers.Broker
    # catalog row so the frontend can surface it without importing this
    # package -- same relationship already documented on that model.
    supports_independent_orders: bool = False

    # ¿`place_oco_order()` de esta clase habla con un OCO NATIVO del exchange
    # (una sola llamada, y el propio exchange cancela la pierna que no se
    # ejecutó), o levanta NotImplementedError?
    #
    # `False` por defecto a propósito: un broker nuevo no tiene OCO hasta que
    # alguien lo implementa y lo declara, y con este flag en False el motor
    # coloca TP y SL como dos órdenes normales y se encarga él mismo de
    # cancelar la hermana cuando una llena (ver
    # `workflows/execution/position_manager.py`). Antes de este flag, un
    # `order_mode="oco"` contra Bitunix reventaba con NotImplementedError en
    # el instante del fill -- o sea, con la posición ya abierta y sin
    # protección, el peor momento posible para descubrirlo.
    supports_oco: bool = False

    @abstractmethod
    def connect(self) -> None:
        """
        Establish a connection to the broker's API or trading platform.
        """
        pass

    @abstractmethod
    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        """
        Retrieve the order book for a specific trading symbol.

        Args:
            symbol (str): The trading pair symbol (e.g., 'BTC/USD').
            limit (int): The maximum number of entries to retrieve (default is 20).

        Returns:
            dict: A dictionary containing the order book data.
        """
        pass

    @abstractmethod
    def list_active(self) -> list:
        pass

    @abstractmethod
    def get_balance(self, market: str = "spot") -> dict[str, float]:
        """
        Retrieve the AVAILABLE balance per asset.

        Args:
            market: "spot" (por defecto) o "futures". Ver
                `AccountDataProvider.get_balance` para el detalle de qué
                cuenta como "disponible" en cada broker.

        Returns:
            dict[str, float]: activo -> saldo disponible.
        """
        pass

    # ── Órdenes vivas en el exchange ────────────────────────────────────
    # Concretos (no abstractos) y delegando en `account_data_provider`: así
    # cualquier broker que ya tenga proveedor de datos de cuenta los hereda
    # sin tocar su clase, y los que no (PaperBroker, MT5) fallan con un
    # mensaje claro en vez de romper por método ausente.

    def get_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[dict]:
        """Órdenes pendientes en el exchange. Ver
        `AccountDataProvider.get_open_orders` para la semántica de `symbol`."""
        provider = getattr(self, "account_data_provider", None)
        if provider is None:
            raise NotImplementedError(f"{type(self).__name__} no expone órdenes del exchange.")
        return provider.get_open_orders(market, symbol)

    def cancel_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[str]:
        """Cancela las pendientes y devuelve los ids cancelados."""
        provider = getattr(self, "account_data_provider", None)
        if provider is None:
            raise NotImplementedError(f"{type(self).__name__} no sabe cancelar órdenes del exchange.")
        return provider.cancel_open_orders(market, symbol)

    @abstractmethod
    def get_ticker(self, symbol: str) -> float:
        """
        Retrieve the latest price ticker for a specific trading symbol.

        Args:
            symbol (str): The trading pair symbol (e.g., 'BTC/USD').

        Returns:
            float: The latest price of the trading pair.
        """
        pass

    @abstractmethod
    def place_order(self, order: OrderRequest) -> tuple[OrderAck, list[Fill]]:
        """
        Place a new order in the market.

        Args:
            order (OrderRequest): The order request object containing order details.

        Returns:
            tuple[OrderAck, list[Fill]]: A tuple containing the order acknowledgment and a list of fills.
        """
        pass
    
    @abstractmethod
    def cancel_order(self, symbol: str, order_id: str, market: str = "spot") -> OrderAck:
        """
        Cancel an existing order.

        Args:
            symbol (str): The trading pair symbol (e.g., 'BTC/USD').
            order_id (str): The unique identifier of the order to cancel.
            market (str): "spot" (por defecto) o "futures". Opcional a
                propósito, para que los llamadores que no distinguen (el
                simulador, MT5) sigan invocando con dos argumentos. Importa
                en los brokers cuyas dos cuentas viven en APIs distintas: en
                Bitunix, cancelar el TP de una posición de FUTUROS por la vía
                de spot no encuentra nada y devuelve un OK falso.

        Returns:
            OrderAck: An acknowledgment of the canceled order.
        """
        pass

    def get_order_status(self, symbol: str, order_id: str, market: str = "spot") -> OrderStatus:
        """El estado de una orden ya colocada.

        Concreto, no abstracto, y derivado de `get_open_orders()`: lo que
        sigue en la lista de PENDIENTES está `NEW`, lo que ya no está se
        cerró. Eso vale para cualquier broker que exponga órdenes vivas, sin
        pedirle un endpoint nuevo -- y un broker que sepa responder con más
        precisión (Bitunix consulta la orden concreta; PaperBroker mira su
        propio estado) lo sobrescribe.

        "Ya no está en pendientes" se traduce a `FILLED` y no a `CANCELED`
        porque el motor SÍ sabe distinguirlas: una cancelación la ordenó él y
        la tiene registrada (ver `workflows/execution/order_tracker.py`), así
        que lo que desaparece sin que nadie lo cancelara es un fill.

        Lo usa el tracker de órdenes para enterarse de que una entrada llenó
        cuando el broker no tiene stream de datos de usuario -- que hoy son
        todos, ver `app/brokers/market_data/binance.py` (su
        `start_user_socket` está comentado)."""
        for order in self.get_open_orders(market, symbol):
            if str(order.get("order_id") or order.get("orderId") or "") == str(order_id):
                return OrderStatus.NEW
        return OrderStatus.FILLED
    
    @abstractmethod
    def update_order(self, symbol: str, order_id: str) -> OrderAck:
        pass
    
    @abstractmethod
    def place_oco_order(self, symbol: str, side: Side, quantity: float, take_profit_price: float, stop_price: float, stop_limit_price: float) -> tuple[str, OrderAck, OrderAck]:
        pass    
    
    @abstractmethod
    def cancel_oco(self, symbol: str, oco_list_id: int) -> OrderAck:
        pass

    @abstractmethod
    def update_oco(self, entry: Entry, new_tp: float, new_sl: float, new_sl_limit:float) -> tuple[str, OrderAck, OrderAck]:
        pass

    @abstractmethod
    def get_positions(self) -> dict:
        """
        Retrieve the current open positions.

        Returns:
            dict: A dictionary containing details of open positions.
        """
        pass

        
    def on_order_status_change(self, report):
        pass

    def on_candle(self, tick: Candle):
        pass

    def load_csv(symbol:str, timeframe:str, filepath:str):
        pass
