from abc import ABC, abstractmethod
from luarix_trading.core.models.orders import Fill, OrderAck, OrderRequest


class AccountDataProvider(ABC):
    """
    Abstract base class for implementing a broker interface. 
    Brokers are responsible for handling connections, managing orders, and retrieving market data.
    """

    @abstractmethod
    def get_balance(self, market: str = "spot") -> dict[str, float]:
        """
        Retrieve the AVAILABLE balance per asset.

        "Available" and not "total": es el saldo con el que se puede operar
        ahora mismo, que es la pregunta que hace un grafo antes de entrar.
        Lo bloqueado (`locked` en Binance, `balanceLocked` en el spot de
        Bitunix, `margin`/`frozen` en sus futuros) queda fuera.

        Args:
            market: "spot" (por defecto) o "futures". Un broker que no
                soporte el mercado pedido debe levantar `NotImplementedError`
                en vez de devolver el otro en silencio.

        Returns:
            dict[str, float]: activo -> saldo disponible.
        """
        pass

    def get_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[dict]:
        """Órdenes pendientes (colocadas y sin llenar) en el exchange.

        `symbol` vacío = todos los pares, cuando el broker lo permita. No
        todos: el spot de Bitunix exige un símbolo, y en ese caso la
        implementación debe decirlo levantando, nunca devolver `[]` -- una
        lista vacía se lee como "no tienes órdenes", que es justo la
        conclusión equivocada.

        Sin implementar por defecto: un broker que no sepa listarlas debe
        fallar de forma explícita en vez de aparentar una cuenta limpia.
        """
        raise NotImplementedError(f"{type(self).__name__} no sabe listar órdenes pendientes.")

    def cancel_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[str]:
        """Cancela las órdenes pendientes y devuelve los ids cancelados.

        Mismo criterio que `get_open_orders` con `symbol`. Devolver la lista
        de ids (y no un booleano) permite que el grafo registre exactamente
        qué se canceló."""
        raise NotImplementedError(f"{type(self).__name__} no sabe cancelar órdenes.")

   