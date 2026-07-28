from datetime import datetime, timezone
import time

import pandas as pd
import requests
from bitunix import BitunixClient

from app.brokers.bitunix_response import unwrap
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
        # Full real Bitunix kline interval codes (client.get_kline_data's own
        # docstring: "1,3,5,15,30,60,120,240,360,720,D,M,W") -- was missing
        # "3m"/"2h"/"6h"/"12h"/"1w"/"1M" entirely, so requesting any of those
        # silently fell through to the "60" (1h) default instead of erroring,
        # a silent-wrong-data bug. "1M" (monthly) in particular is real and
        # gives Bitunix's full available history in one call -- it just had
        # nowhere to map to before this.
        interval_map = {
            "1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30",
            "1h": "60", "2h": "120", "4h": "240", "6h": "360", "12h": "720",
            "1d": "D", "1w": "W", "1M": "M",
        }
        raw = self.client.get_kline_data(symbol, interval_map.get(interval, "60"))
        # `on_null=[]` conserva el comportamiento previo para "no hay velas en
        # ese rango" (respuesta correcta con `data: null`), pero un RECHAZO
        # ahora levanta en vez de devolver una lista vacía. Antes las dos
        # cosas eran indistinguibles: un símbolo mal escrito, un intervalo no
        # soportado o unas credenciales caducadas daban exactamente el mismo
        # "0 velas" que un rango sin datos, y `ensure_coverage` se quedaba
        # reintentando un hueco que nunca se iba a llenar.
        klines = unwrap(raw, "la consulta de velas", on_null=[])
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
        # Sin `on_null`: un precio no tiene valor neutro razonable. El `0.0`
        # que devolvía antes ante un rechazo era el peor resultado posible --
        # se propagaba a cálculos de cantidad y niveles como si fuera real.
        data = unwrap(self.client.get_latest_price(symbol), "la consulta del último precio")
        if isinstance(data, str):
            return float(data)
        return float(data.get("price", 0.0))

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        return unwrap(self.client.get_depth_data(symbol, 2), "la consulta del libro de órdenes", on_null={})
