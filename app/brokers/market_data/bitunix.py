from datetime import datetime, timezone
import time

import pandas as pd
import requests
from bitunix import BitunixClient

from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle


class BitunixMarketDataProvider(MarketDataProvider):

    def __init__(self, api_key: str, api_secret: str, base_url: str = "https://api.bitunix.com"):
        self.client = BitunixClient(api_key, api_secret)
        self.base_url = base_url
        self.session = requests.Session()

    def get_last_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[Candle]:
        interval_map = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "1d": "1440"}
        raw = self.client.get_kline_data(symbol, interval_map.get(interval, "60"))
        klines = raw.get("data", raw) if isinstance(raw, dict) else raw
        candles = []
        for item in klines[:limit]:
            if isinstance(item, dict):
                candles.append(Candle(
                    symbol=symbol,
                    timeframe=interval,
                    open_time=self._ms_to_datetime(int(item["t"])),
                    open=float(item["o"]),
                    high=float(item["h"]),
                    low=float(item["l"]),
                    close=float(item["c"]),
                    volume=float(item["v"]),
                    close_time=self._ms_to_datetime(int(item["T"])),
                    is_closed=True,
                ))
        return candles

    def get_historical_candles(
        self,
        symbol: str,
        interval: str,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
        format: DataFormat = DataFormat.OHLCV,
    ) -> list[Candle] | pd.DataFrame:
        candles = self.get_last_candles(symbol, interval, limit or 500)
        if format == DataFormat.CANDLE:
            return candles
        data = [{
            "date": c.open_time, "open": c.open, "high": c.high,
            "low": c.low, "close": c.close, "volume": c.volume,
            "close_time": c.close_time,
        } for c in candles]
        return pd.DataFrame(data)

    def async_get_candles(self, symbol: str, interval: str = "1m", limit: int = 100):
        pass

    def get_last_price(self, symbol: str) -> float:
        raw = self.client.get_latest_price(symbol)
        data = raw.get("data", {}) if isinstance(raw, dict) else {}
        return float(data.get("price", 0.0))

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        raw = self.client.get_depth_data(symbol, 2)
        return raw.get("data", raw) if isinstance(raw, dict) else {}
