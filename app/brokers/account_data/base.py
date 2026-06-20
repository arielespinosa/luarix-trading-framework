from abc import ABC, abstractmethod
from app.core.models.orders import Fill, OrderAck, OrderRequest


class AccountDataProvider(ABC):
    """
    Abstract base class for implementing a broker interface. 
    Brokers are responsible for handling connections, managing orders, and retrieving market data.
    """

    @abstractmethod
    def get_balance(self) -> dict[str, float]:
        """
        Retrieve the account balance for all assets.

        Returns:
            dict[str, float]: A dictionary mapping asset symbols to their respective balances.
        """
        pass

   