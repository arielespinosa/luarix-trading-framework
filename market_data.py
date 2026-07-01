from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from binance.enums import KLINE_INTERVAL_1MONTH
import pandas as pd
from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.market_data.provider import DataFormat

if TYPE_CHECKING:
    from app.brokers.market_data.provider import MarketDataProvider

# 1. Marcar alto y bajo anual
def get_anual_high_and_low(
    symbol: str, year: int, provider: MarketDataProvider | None = None) -> tuple[float, float]:
    if provider is None:
        provider = BrokerFactory.get_broker(AvailableBrokers.BINANCE, False).market_data_provider
    start, end = datetime(year, 1, 1), datetime(year, 12, 31)
    ticks = provider.get_historical_candles(symbol, start=start, end=end, interval="1M", format=DataFormat.OHLCV)
    return float(ticks["high"].max()), float(ticks["low"].min())


def get_semester_high_and_low(
    symbol: str, year: int, provider: MarketDataProvider | None = None) -> tuple[float, float]:
    if provider is None:
        provider = BrokerFactory.get_broker(AvailableBrokers.BINANCE, False).market_data_provider
    start, end = datetime(year, 1, 1), datetime(year, 6, 30)
    ticks = provider.get_historical_candles(symbol, start=start, end=end, interval=KLINE_INTERVAL_1MONTH , format=DataFormat.OHLCV)
    return float(ticks["high"].max()), float(ticks["low"].min())



def get_historical_ohlcv(market_data_provider, symbol: str, interval: str = "1m", limit: int = 500) -> pd.DataFrame:
    candles = market_data_provider.get_last_candles(symbol, interval, limit)
    return candles
    return pd.DataFrame([{
        'open': c.open, 'high': c.high, 'low': c.low, 'close': c.close, 'volume': c.volume
    } for c in candles])
    