from functools import lru_cache

from binance import Client

from app.brokers.market_data.binance import BinanceMarketDataProvider


@lru_cache
def _get_client() -> Client:
    # Sin API key: los klines históricos son endpoints públicos de Binance.
    return Client()


def get_binance_provider() -> BinanceMarketDataProvider:
    return BinanceMarketDataProvider(_get_client())
