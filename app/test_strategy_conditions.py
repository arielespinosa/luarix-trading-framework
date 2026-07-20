from datetime import datetime

import pandas as pd
import pytest

from app.core.models.market import Candle, Fractal
from app.core.models.signals import Side
from app.strategy.conditions import (
    BB50EntryCondition,
    CounterTrendRequiresSweepCondition,
    LiquiditySweepCondition,
    build_ipda_conditions,
)
from app.strategy.scoring import IPDAScoreCalculator
from app.strategy.types import ConditionResult, MarketState
from app.tradingview.types import EqualLevel, Trend
from app.contexts import IPDAStrategyContext


def make_context(trend: Trend, side: Side) -> IPDAStrategyContext:
    fractal = Fractal(high=200.0, low=50.0, trend=trend, start_date=datetime(2024, 1, 1))
    return IPDAStrategyContext(symbol="TEST", capital=1000.0, start=datetime(2024, 1, 1), fractal=fractal, side=side)


def make_tick(close: float, high: float, low: float) -> Candle:
    return Candle(
        symbol="TEST", timeframe="4h", open_time=datetime(2024, 1, 2),
        open=close, high=high, low=low, close=close, volume=0.0,
    )


def make_flat_df(rows: int = 55, price: float = 100.0) -> pd.DataFrame:
    return pd.DataFrame({"close": [price] * rows, "high": [price] * rows, "low": [price] * rows})


class TestLiquiditySweepCondition:
    def test_valid_sweep_wick_pierces_and_close_recovers(self):
        context = make_context(Trend.BULLISH, Side.BUY)
        context.equal_lows = [EqualLevel(first_index=0, second_index=5, price=95.0, bullish=True)]
        tick = make_tick(close=96.0, high=97.0, low=94.0)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)

        result = LiquiditySweepCondition().evaluate(market)

        assert result.passed is True
        assert result.score == 35
        assert result.detail.price == 95.0

    def test_false_break_close_stays_below_level(self):
        context = make_context(Trend.BULLISH, Side.BUY)
        context.equal_lows = [EqualLevel(first_index=0, second_index=5, price=95.0, bullish=True)]
        tick = make_tick(close=94.5, high=95.5, low=94.0)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)

        result = LiquiditySweepCondition().evaluate(market)

        assert result.passed is False
        assert result.score == 0
        assert result.detail is None

    def test_no_wick_piercing_no_sweep(self):
        context = make_context(Trend.BULLISH, Side.BUY)
        context.equal_lows = [EqualLevel(first_index=0, second_index=5, price=95.0, bullish=True)]
        tick = make_tick(close=96.0, high=97.0, low=95.5)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)

        result = LiquiditySweepCondition().evaluate(market)

        assert result.passed is False


class TestCounterTrendRequiresSweepCondition:
    def _market_with_equal(self, trend: Trend, side: Side, swept: bool):
        context = make_context(trend, side)
        tick = make_tick(close=100.0, high=100.0, low=100.0)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)
        detail = EqualLevel(first_index=0, second_index=5, price=95.0, bullish=True) if swept else None
        market.results["equal"] = ConditionResult(passed=swept, score=35 if swept else 0, detail=detail)
        return market

    def test_counter_trend_buy_without_sweep_is_vetoed(self):
        market = self._market_with_equal(Trend.BEARISH, Side.BUY, swept=False)
        result = CounterTrendRequiresSweepCondition().evaluate(market)
        assert result.passed is False

    def test_counter_trend_buy_with_sweep_passes(self):
        market = self._market_with_equal(Trend.BEARISH, Side.BUY, swept=True)
        result = CounterTrendRequiresSweepCondition().evaluate(market)
        assert result.passed is True

    def test_counter_trend_sell_without_sweep_is_vetoed(self):
        market = self._market_with_equal(Trend.BULLISH, Side.SELL, swept=False)
        result = CounterTrendRequiresSweepCondition().evaluate(market)
        assert result.passed is False

    def test_aligned_trend_does_not_require_sweep(self):
        # SELL en tendencia BEARISH es la dirección prioritaria (sección 5 del documento),
        # no debe exigir barrida de liquidez.
        market = self._market_with_equal(Trend.BEARISH, Side.SELL, swept=False)
        result = CounterTrendRequiresSweepCondition().evaluate(market)
        assert result.passed is True


class TestIPDAScoreCalculator:
    def test_bb50_only_counts_once(self):
        # Precio/high/low completamente planos -> stochastic queda en NaN (sin señal),
        # sin equal_lows/order_blocks -> solo BB50 (banda pegada al precio) y la
        # alineación de tendencia (BUY+BULLISH) deberían sumar puntos.
        context = make_context(Trend.BULLISH, Side.BUY)
        tick = make_tick(close=100.0, high=100.0, low=100.0)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)

        calculator = IPDAScoreCalculator(build_ipda_conditions())
        score, structure = calculator.calculate(market)

        assert score == 25  # 15 (bb50) + 10 (trend alignment)
        assert bool(structure["bb50_entry"]) is True
        assert structure["order_block"] is None

    def test_counter_trend_gate_zeroes_total_score(self):
        # BUY en tendencia BEARISH sin barrida de liquidez -> vetado a 0,
        # sin importar cuántos otros puntos se hayan acumulado.
        context = make_context(Trend.BEARISH, Side.BUY)
        tick = make_tick(close=100.0, high=100.0, low=100.0)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)

        calculator = IPDAScoreCalculator(build_ipda_conditions())
        score, _ = calculator.calculate(market)

        assert score == 0

    def test_aligned_sell_in_bearish_without_sweep_is_not_vetoed(self):
        # Antes del fix, el gate original vetaba TAMBIÉN los SHORTs en BEARISH sin sweep,
        # aunque esa sea la dirección prioritaria del documento (sección 5).
        context = make_context(Trend.BEARISH, Side.SELL)
        tick = make_tick(close=100.0, high=100.0, low=100.0)
        market = MarketState(tick=tick, df=make_flat_df(), context=context)

        calculator = IPDAScoreCalculator(build_ipda_conditions())
        score, _ = calculator.calculate(market)

        # trend_alignment (SELL+BEARISH) + bb50 (precio plano == banda superior), sin veto
        assert score == 25
