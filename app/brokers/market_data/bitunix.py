from datetime import datetime, timezone
import time

import pandas as pd
import requests
from bitunix import BitunixClient

from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle


def _parse_ts(val) -> datetime:
    """Convierte timestamp (ms int o str ISO) a datetime."""
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val / 1000, tz=timezone.utc)
    return datetime.fromisoformat(val.replace("Z", "+00:00"))


class BitunixMarketDataProvider(MarketDataProvider):

    def __init__(self, api_key: str, api_secret: str, base_url: str = "https://api.bitunix.com"):
        self.client = BitunixClient(api_key, api_secret)
        self.base_url = base_url
        self.session = requests.Session()

    def get_last_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[Candle]:
        interval_map = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "1d": "D"}
        raw = self.client.get_kline_data(symbol, interval_map.get(interval, "60"))
        klines = raw.get("data", raw) if isinstance(raw, dict) else raw
        if klines is None:
            klines = []
        candles = []
        for item in klines[:limit]:
            if isinstance(item, dict):
                ts_val = item.get("t") or item.get("ts")
                ts_close = item.get("T") or item.get("ts")
                candles.append(Candle(
                    symbol=symbol,
                    timeframe=interval,
                    open_time=_parse_ts(ts_val),
                    open=float(item.get("o", item.get("open", 0))),
                    high=float(item.get("h", item.get("high", 0))),
                    low=float(item.get("l", item.get("low", 0))),
                    close=float(item.get("c", item.get("close", 0))),
                    volume=float(item.get("v", item.get("volume", 0))),
                    close_time=_parse_ts(ts_close),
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
        candles = self.get_last_candles(symbol, interval, limit or 201)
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
        if isinstance(data, str):
            return float(data)
        return float(data.get("price", 0.0))

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        raw = self.client.get_depth_data(symbol, 2)
        return raw.get("data", raw) if isinstance(raw, dict) else {}
