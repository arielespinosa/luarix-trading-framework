from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timezone
from enum import Enum

import pandas as pd


class Trend(Enum):
    """Direccion de la tendencia.

    Definido aca (y no importado) desde que `tradingview/` salio de este
    repo: ese paquete era el port del indicador SMC de LuxAlgo, o sea
    logica de indicadores -- territorio de `pandas-luarix`, no de un
    paquete de brokers. `Fractal.trend` era su unico consumidor dentro de
    este paquete, asi que arrastrar 362 lineas de estructuras SMC por un
    enum de dos valores no tenia sentido. Los valores se conservan
    identicos (-1/1) para no romper nada ya serializado.
    """

    BEARISH = -1
    BULLISH = 1


@dataclass(frozen=True)
class Candle:
    symbol: str
    timeframe: str
    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: datetime | None = None
    is_closed: bool = True

    @staticmethod
    def from_binance(msg: dict) -> Candle:
        k = msg["k"]

        return Candle(
            symbol=k["s"],
            timeframe=k["i"],
            open_time=datetime.fromtimestamp(k["t"] / 1000, tz=UTC),
            open=float(k["o"]),
            high=float(k["h"]),
            low=float(k["l"]),
            close=float(k["c"]),
            volume=float(k["v"]),
            close_time=datetime.fromtimestamp(k["T"] / 1000, tz=UTC),
            is_closed=k["x"],
        )
    
    @classmethod
    def from_close(
        cls,
        close: float,
        symbol: str = "BTCUSDT",
        timeframe: str = "1m",
    ) -> "Candle":
        now = datetime.now(timezone.utc)
        return cls(
            symbol=symbol,
            timeframe=timeframe,
            open_time=now,
            close_time=now,
            open=close,
            high=close,
            low=close,
            close=close,
            volume=0.0,
        )

    @classmethod
    def from_dataframe_row(cls, symbol:str, timeframe:str, row: pd.Series) -> Candle:
        return cls(
            symbol=symbol,
            timeframe=timeframe,
            open_time=pd.to_datetime(row["date"]),
            close_time=pd.to_datetime(row["close_time"]) if "close_time" in row else None,
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row["volume"]),
            is_closed=row.get("is_closed", True),
        )

@dataclass
class Fractal:
    """
    Fractal marcado manualmente por Luis.
    Define el contexto institucional del mercado (pasos 1-3 del análisis previo).
    """
    high:       float     # alto del fractal
    low:        float     # bajo del fractal
    trend:      Trend     # tendencia
    start_date: datetime  # inicio del mes donde comienza el fractal
    high_index: int | None = None  # bar_index en el daily df donde nació el high
    low_index:  int | None = None  # bar_index en el daily df donde nació el low


@dataclass(frozen=True)
class MarketSnapshot:
    prices: dict[str, float]
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    spreads: dict[str, float] = field(default_factory=dict)

    def get_price(self, symbol: str) -> float:
        if symbol not in self.prices:
            raise KeyError(f"No market price available for {symbol}")
        return self.prices[symbol]

    def get_spread(self, symbol: str) -> float | None:
        return self.spreads.get(symbol)


class Market:
    def __init__(self, prices: dict[str, float] | None = None):
        self.prices = prices or {}

    def get_price(self, symbol: str) -> float:
        if symbol not in self.prices:
            raise KeyError(f"No market price available for {symbol}")
        return self.prices[symbol]

    def update_price(self, symbol: str, price: float):
        self.prices[symbol] = price

    def snapshot(self) -> MarketSnapshot:
        return MarketSnapshot(prices=dict(self.prices))


