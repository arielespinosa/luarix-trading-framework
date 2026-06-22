from datetime import datetime
from app.brokers.factory import BrokerFactory, AvailableBrokers
from app.brokers.market_data.binance import DataFormat


binance_provider = BrokerFactory.get_broker(AvailableBrokers.BINANCE, False)


# 1. Marcar alto y bajo anual
def get_anual_high_and_low(symbol: str, year: int):
    start, end = datetime(year, 1, 1), datetime(year, 12, 31)
    ticks = binance_provider.market_data_provider.get_historical_candles(symbol, start=start, end=end, interval="12M", format=DataFormat.OHLCV)
    return ticks["high"], ticks["low"]


def get_semester_high_and_low(symbol: str, year: int):
    start, end = datetime(year, 1, 1), datetime(year, 12, 31)
    ticks = binance_provider.market_data_provider.get_historical_candles(symbol, start=start, end=end, interval="6M", format=DataFormat.OHLCV)
    
    if len(ticks) == 1:
        return ticks["high"], ticks["low"]
    second_semester = ticks.iloc[1]
    return second_semester["high"], second_semester["low"]
    