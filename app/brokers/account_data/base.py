from abc import ABC, abstractmethod
from app.core.models.orders import Fill, OrderAck, OrderRequest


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

   