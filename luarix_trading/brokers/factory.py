from enum import Enum

from luarix_trading.brokers.base import Broker
from luarix_trading.brokers.binance import BinanceBroker
from luarix_trading.brokers.bitunix import BitunixBroker
from luarix_trading.brokers.credentials import BrokerCredentials
from luarix_trading.brokers.paper import PaperBroker


class AvailableBrokers(Enum):
    """Brokers disponibles en el framework."""
    PAPER = "PAPER"
    BINANCE = "BINANCE"
    BITUNIX = "BITUNIX"
    KUCOIN = "KUCOIN"
    MT5 = "MT5"


class BrokerFactory:
    """Factory para obtener instancias de brokers configuradas correctamente.

    Centraliza la creación de brokers y la selección de credenciales según
    el entorno (testnet vs producción). A partir de este refactor, ya NO
    lee `config.settings` directamente -- el caller pasa `credentials`,
    `trading_mode` y `allow_live_trading` explícitos, para que `app` sea
    importable como paquete instalado sin depender del módulo `config` de
    la raíz del repo.
    """

    @classmethod
    def get_broker(
        cls,
        broker_name: str | AvailableBrokers,
        testnet: bool | None = True,
        test_order: bool = True,
        credentials: BrokerCredentials | None = None,
        trading_mode: str = "testnet",
        allow_live_trading: bool = False,
    ) -> Broker:
        """Devuelve una instancia del broker solicitado, lista para usar.

        Args:
            broker_name: El broker deseado (usar AvailableBrokers.BINANCE).
            testnet:     Si True, conecta a la testnet (dinero ficticio).
            test_order:  Si True, las órdenes se validan pero NO se ejecutan.
            credentials: Credenciales del broker (ver BrokerCredentials).
                         Requerido para BINANCE/BITUNIX; ignorado para PAPER.
            trading_mode: Ver config.settings.TRADING_MODE ("paper"|"testnet"|"live").
            allow_live_trading: Ver config.settings.ALLOW_LIVE_TRADING -- gate de
                         seguridad extra contra ejecuciones accidentales en real.

        Returns:
            Instancia del broker configurada, o None si el broker no existe.

        Ejemplo de uso:
            creds = BrokerCredentials(api_key=..., api_secret=..., test_api_key=..., test_api_secret=...)
            broker = BrokerFactory.get_broker(AvailableBrokers.BINANCE, testnet=True, credentials=creds)
        """
        broker = None
        match broker_name:
            case AvailableBrokers.PAPER:
                broker = cls.__create_paper__()
            case AvailableBrokers.BINANCE:
                broker = cls.__create_binance__(credentials, testnet, test_order, trading_mode, allow_live_trading)
            case AvailableBrokers.BITUNIX:
                broker = cls.__create_bitunix__(credentials, testnet, trading_mode, allow_live_trading)
            case AvailableBrokers.MT5:
                pass
            case _:
                pass
        return broker

    @classmethod
    def __create_paper__(cls):
        return PaperBroker()

    @classmethod
    def __create_binance__(
        cls,
        credentials: BrokerCredentials | None,
        testnet: bool | None,
        test_order: bool,
        trading_mode: str,
        allow_live_trading: bool,
    ) -> BinanceBroker:
        if credentials is None:
            raise ValueError("BrokerFactory.get_broker(BINANCE, ...) requires `credentials=BrokerCredentials(...)`")
        api_key, api_secret = credentials.resolve(bool(testnet))
        return BinanceBroker(
            api_key=api_key,
            api_secret=api_secret,
            testnet=testnet,
            test_order=test_order,
            trading_mode=trading_mode,
            allow_live_trading=allow_live_trading,
        )

    @classmethod
    def __create_bitunix__(
        cls,
        credentials: BrokerCredentials | None,
        testnet: bool | None,
        trading_mode: str,
        allow_live_trading: bool,
    ) -> BitunixBroker:
        if credentials is None:
            raise ValueError("BrokerFactory.get_broker(BITUNIX, ...) requires `credentials=BrokerCredentials(...)`")
        api_key, api_secret = credentials.resolve(bool(testnet))
        return BitunixBroker(
            api_key=api_key,
            api_secret=api_secret,
            trading_mode=trading_mode,
            allow_live_trading=allow_live_trading,
        )
