from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum

import pandas as pd
from luarix_trading.core.models.market import Candle


class DataFormat(Enum):
    OHLCV = "ohlcv"
    CANDLE = "candle"


class MarketDataProvider(ABC):

    def _ms_to_datetime(self, value: int) -> datetime:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)

    def get_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[Candle]:
        return self.get_last_candles(symbol=symbol, interval=interval, limit=limit)

    @abstractmethod
    def get_historical_candles(
        self, 
        symbol: str, 
        interval: str = "1m", 
        start: datetime | None = None, 
        end: datetime | None = None,  
        limit: int | None = None, 
        format: DataFormat = DataFormat.OHLCV
    ) -> list[Candle] | pd.DataFrame:
        pass

    @abstractmethod
    def async_get_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[Candle]:
        pass

    @abstractmethod
    def get_last_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[Candle] | pd.DataFrame:
        pass

    @abstractmethod
    def get_last_price(self, symbol: str) -> float:
        pass

    @abstractmethod
    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        pass

    
