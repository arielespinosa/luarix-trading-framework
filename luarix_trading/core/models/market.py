from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

# `Candle` salio a luarix-exchange-library (es lo que devuelven los brokers).
# Se reexporta para que `luarix_trading.core.models.market.Candle` siga
# funcionando y sea la MISMA clase.
from luarix_exchange.models.market import Candle  # noqa: F401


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


