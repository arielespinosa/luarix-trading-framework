from enum import Enum

from config.settings import (
    ALLOW_LIVE_TRADING,
    BINANCE_API_KEY,
    BINANCE_API_SECRET,
    TEST_BINANCE_API_KEY,
    TEST_BINANCE_API_SECRET,
    TRADING_MODE,
)
from app.brokers.binance import BinanceBroker


class AvailableBrokers(Enum):
    BINANCE = " BINANCE"
    KUCOIN = "KUCOIN"

class BrokerFactory:

    @classmethod
    def get_broker(
        cls, 
        broker_name: str | AvailableBrokers,
        testnet: bool | None = True,
        test_order: bool = True,
    ):
        broker = None
        match broker_name:
            case AvailableBrokers.BINANCE:
                api_key = BINANCE_API_KEY
                api_secret = BINANCE_API_SECRET
                broker = cls.__create_binance__(api_key, api_secret, testnet, test_order)
            case _:
                pass
        return broker

    @classmethod
    def __create_binance__(
        cls,
        api_key: str | None = None,
        api_secret: str | None = None,
        testnet: bool | None = True,
        test_order: bool = True,
    ) -> BinanceBroker:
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
