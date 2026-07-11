from __future__ import annotations

from app.core.models.signals import Side
from app.strategy.base import StrategyCondition
from app.strategy.types import ConditionResult, MarketState
from app.tradingview.bbands import bb50
from app.tradingview.stochastic_oscillator import stochastic_oscillator
from app.tradingview.types import EqualLevel, OrderBlock, Trend


class LiquiditySweepCondition(StrategyCondition):
    """
    Detecta una barrida de liquidez (liquidity sweep) sobre un nivel ya marcado
    como igual por el SMCIndicator (context.equal_highs/equal_lows) — NO calcula
    si existen altos/bajos iguales, eso ya lo hizo el indicador antes. Aquí solo
    se comprueba si el precio actual perforó ese nivel con la mecha y el cierre
    lo recuperó (sweep válido) o lo rompió (falso quiebre / continuación).
    """

    key = "equal"
    score = 35

    def evaluate(self, market: MarketState) -> ConditionResult:
        tick = market.tick
        context = market.context
        swept: EqualLevel | None = None

        if context.trend == Trend.BULLISH:
            # LONG: bajos iguales como zona de liquidez debajo del precio
            for eql in context.equal_lows:
                if tick.low < eql.price:
                    # Cierre por debajo del nivel -> falso quiebre / continuación bajista
                    swept = eql if tick.close > eql.price else None
                    break
        elif context.trend == Trend.BEARISH:
            # SHORT: altos iguales como zona de liquidez encima del precio
            for eqh in context.equal_highs:
                if tick.high > eqh.price:
                    swept = eqh if tick.close < eqh.price else None
                    break

        return ConditionResult(passed=swept is not None, score=self.score if swept else 0, detail=swept)


class OrderBlockConfluenceCondition(StrategyCondition):
    """
    Busca el Order Block no mitigado más cercano al nivel de liquidez barrido por
    LiquiditySweepCondition. Debe evaluarse DESPUÉS de esa condición en la lista
    de build_ipda_conditions(), ya que reusa su resultado en vez de recalcularlo.
    """

    key = "order_block"
    score = 25

    def evaluate(self, market: MarketState) -> ConditionResult:
        equal_result = market.results.get("equal")
        equal = equal_result.detail if equal_result else None
        if not equal:
            return ConditionResult(passed=False, score=0, detail=None)

        context = market.context
        is_buy = context.trend == Trend.BULLISH
        best: OrderBlock | None = None
        for ob in context.order_blocks:
            if ob.mitigated:
                continue
            # BUY: OB debajo del EQL -> el más cercano (top más alto)
            if is_buy and ob.top < equal.price:
                if best is None or ob.top > best.top:
                    best = ob
            # SELL: OB encima del EQH -> el más cercano (bottom más bajo)
            if not is_buy and ob.bottom > equal.price:
                if best is None or ob.bottom < best.bottom:
                    best = ob

        return ConditionResult(passed=best is not None, score=self.score if best else 0, detail=best)


class StochasticDivergenceCondition(StrategyCondition):
    key = "divergence"
    score = 20

    def evaluate(self, market: MarketState) -> ConditionResult:
        df = market.df
        divergence: Trend | None = None

        if len(df) >= 20:
            stoch = stochastic_oscillator(df)
            k = stoch["slow_k"].dropna()
            close = df["close"].iloc[-len(k):]

            if len(k) >= 20:
                mid = len(k) // 2
                close_low_first, close_low_second = close.iloc[:mid].min(), close.iloc[mid:].min()
                k_low_first, k_low_second = k.iloc[:mid].min(), k.iloc[mid:].min()
                close_high_first, close_high_second = close.iloc[:mid].max(), close.iloc[mid:].max()
                k_high_first, k_high_second = k.iloc[:mid].max(), k.iloc[mid:].max()

                if close_low_second < close_low_first and k_low_second > k_low_first:
                    divergence = Trend.BULLISH
                elif close_high_second > close_high_first and k_high_second < k_high_first:
                    divergence = Trend.BEARISH

        return ConditionResult(passed=divergence is not None, score=self.score if divergence else 0, detail=divergence)


class StochasticOversoldCondition(StrategyCondition):
    key = "stochastic_in_over_sell"
    score = 15
    applies_to = Side.BUY

    def evaluate(self, market: MarketState) -> ConditionResult:
        df = market.df
        oversold = False
        if len(df) >= 20:
            stoch = stochastic_oscillator(df)
            last_k = stoch["slow_k"].dropna()
            oversold = len(last_k) > 0 and last_k.iloc[-1] < 20
        return ConditionResult(passed=oversold, score=self.score if oversold else 0, detail=oversold)


class StochasticOverboughtCondition(StrategyCondition):
    key = "stochastic_in_over_buy"
    score = 15
    applies_to = Side.SELL

    def evaluate(self, market: MarketState) -> ConditionResult:
        df = market.df
        overbought = False
        if len(df) >= 20:
            stoch = stochastic_oscillator(df)
            last_k = stoch["slow_k"].dropna()
            overbought = len(last_k) > 0 and last_k.iloc[-1] > 80
        return ConditionResult(passed=overbought, score=self.score if overbought else 0, detail=overbought)


class BB50EntryCondition(StrategyCondition):
    key = "bb50_entry"
    score = 15

    def evaluate(self, market: MarketState) -> ConditionResult:
        df = market.df
        tick = market.tick
        context = market.context
        entry = False

        if len(df) >= 50:
            bb_upper, _, bb_lower = bb50(df["close"])
            if bb_upper is not None and not bb_upper.empty and bb_lower is not None and not bb_lower.empty:
                if context.side == Side.BUY:
                    entry = tick.close <= bb_lower.iloc[-1]
                elif context.side == Side.SELL:
                    entry = tick.close >= bb_upper.iloc[-1]

        return ConditionResult(passed=entry, score=self.score if entry else 0, detail=entry)


class TrendAlignmentCondition(StrategyCondition):
    key = "trend_alignment"
    score = 10

    def evaluate(self, market: MarketState) -> ConditionResult:
        context = market.context
        is_buy = context.side == Side.BUY
        aligned = (is_buy and context.trend == Trend.BULLISH) or (not is_buy and context.trend == Trend.BEARISH)
        return ConditionResult(passed=aligned, score=self.score if aligned else 0, detail=aligned)


class CounterTrendRequiresSweepCondition(StrategyCondition):
    """
    Regla crítica IPDA (docs/Estrategia Luis.md, secciones 5 y 7): en la dirección
    contraria a la tendencia HTF solo se opera tras una barrida de liquidez
    confirmada. En la dirección alineada con la tendencia (la prioritaria) no se
    exige sweep. Si falla, veta el score total de la entrada — ver IPDAScoreCalculator.
    Debe evaluarse DESPUÉS de LiquiditySweepCondition, ya que reusa su resultado.

    Corrige el gate original de calc_strategy_score (`if trend == BEARISH and not
    equal: return 0`), que vetaba TODAS las entradas en BEARISH sin sweep —
    incluyendo SHORTs alineados con la tendencia, que según la sección 5 del
    documento son la dirección prioritaria y no deberían exigir barrida.
    """

    key = "counter_trend_gate"
    required = True

    def evaluate(self, market: MarketState) -> ConditionResult:
        context = market.context
        equal_result = market.results.get("equal")
        swept = bool(equal_result and equal_result.detail)

        is_buy = context.side == Side.BUY
        counter_trend = (is_buy and context.trend == Trend.BEARISH) or (not is_buy and context.trend == Trend.BULLISH)

        passed = swept if counter_trend else True
        return ConditionResult(passed=passed, score=0, detail=passed)


def build_ipda_conditions() -> list[StrategyCondition]:
    """Orden real de evaluación: `equal` debe ir antes que `order_block` y `counter_trend_gate`,
    que reusan su resultado en vez de recalcular la barrida de liquidez."""
    return [
        LiquiditySweepCondition(),
        CounterTrendRequiresSweepCondition(),
        OrderBlockConfluenceCondition(),
        StochasticDivergenceCondition(),
        StochasticOversoldCondition(),
        StochasticOverboughtCondition(),
        BB50EntryCondition(),
        TrendAlignmentCondition(),
    ]
