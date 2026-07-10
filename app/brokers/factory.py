from enum import Enum

from app.brokers.base import Broker
from app.brokers.paper import PaperBroker
from config.settings import (
    ALLOW_LIVE_TRADING,
    BINANCE_API_KEY,
    BINANCE_API_SECRET,
    BITUNIX_API_KEY,
    BITUNIX_API_SECRET,
    TEST_BINANCE_API_KEY,
    TEST_BINANCE_API_SECRET,
    TEST_BITUNIX_API_KEY,
    TEST_BITUNIX_API_SECRET,
    TRADING_MODE,
)
from app.brokers.binance import BinanceBroker
from app.brokers.bitunix import BitunixBroker
from app.brokers.mt5 import MT5Broker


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
    el entorno (testnet vs producción), leyendo la configuración desde
    las variables de entorno definidas en config/settings.py.
    """

    @classmethod
    def get_broker(cls, broker_name: str | AvailableBrokers, testnet: bool | None = True, test_order: bool = True) -> Broker:
        """Devuelve una instancia del broker solicitado, lista para usar.

        Punto de entrada principal del framework para obtener un broker.
        Selecciona automáticamente las credenciales correctas según si se opera
        en testnet o en producción.

        Args:
            broker_name: El broker deseado (usar AvailableBrokers.BINANCE).
            testnet:     Si True, conecta a la testnet de Binance (dinero ficticio).
                         Si False, conecta a producción (dinero real).
            test_order:  Si True, las órdenes se validan pero NO se ejecutan.
                         Útil para verificar que los parámetros son correctos
                         antes de operar en real.

        Returns:
            Instancia del broker configurada, o None si el broker no existe.

        Ejemplo de uso:
            broker = BrokerFactory.get_broker(AvailableBrokers.BINANCE, testnet=True)
            ack, fills = broker.place_order(my_order)
        """
        broker = None
        match broker_name:
            case AvailableBrokers.PAPER:
                broker = cls.__create_paper__()
            case AvailableBrokers.BINANCE:
                api_key = BINANCE_API_KEY
                api_secret = BINANCE_API_SECRET
                broker = cls.__create_binance__(api_key, api_secret, testnet, test_order)
            case AvailableBrokers.BITUNIX:
                api_key = BITUNIX_API_KEY
                api_secret = BITUNIX_API_SECRET
                broker = cls.__create_bitunix__(api_key, api_secret, testnet)
            case AvailableBrokers.MT5:
                broker = MT5Broker(
                    login=0,  # TODO: Ver de donde sacar estos datos
                    password="",
                    server="",
                )
            case _:
                pass
        return broker

    @classmethod
    def __create_paper__(cls):
        return PaperBroker()
    
    @classmethod
    def __create_binance__(
        cls,
        api_key: str | None = None,
        api_secret: str | None = None,
        testnet: bool | None = True,
        test_order: bool = True,
    ) -> BinanceBroker:
        """Crea e inicializa una instancia de BinanceBroker con las credenciales correctas.

        Selecciona las credenciales según el entorno:
            testnet=True  → usa TEST_BINANCE_API_KEY / TEST_BINANCE_API_SECRET
            testnet=False → usa BINANCE_API_KEY / BINANCE_API_SECRET (producción)

        El TRADING_MODE y ALLOW_LIVE_TRADING se leen de config para añadir
        una capa extra de seguridad contra ejecuciones accidentales en real.

        Args:
            api_key:    Clave API (opcional — si no se pasa, se lee de config).
            api_secret: Secreto API (opcional — si no se pasa, se lee de config).
            testnet:    Si True, usa credenciales y servidor de testnet.
            test_order: Si True, las órdenes solo se validan, no se ejecutan.

        Returns:
            BinanceBroker configurado y listo para usar.
        """
        key = api_key or BINANCE_API_KEY if not testnet else TEST_BINANCE_API_KEY
        secret = api_secret or BINANCE_API_SECRET if not testnet else TEST_BINANCE_API_SECRET
        use_testnet = testnet

        return BinanceBroker(
            api_key=key,
            api_secret=secret,
            testnet=use_testnet,
            test_order=test_order,
            trading_mode=TRADING_MODE,
            allow_live_trading=ALLOW_LIVE_TRADING,
        )

    @classmethod
    def __create_bitunix__(
        cls,
        api_key: str | None = None,
        api_secret: str | None = None,
        testnet: bool | None = True,
    ) -> BitunixBroker:
        key = api_key or BITUNIX_API_KEY if not testnet else TEST_BITUNIX_API_KEY
        secret = api_secret or BITUNIX_API_SECRET if not testnet else TEST_BITUNIX_API_SECRET

        return BitunixBroker(
            api_key=key,
            api_secret=secret,
            trading_mode=TRADING_MODE,
            allow_live_trading=ALLOW_LIVE_TRADING,
        )
