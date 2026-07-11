from __future__ import annotations

from app.strategy.base import StrategyCondition
from app.strategy.types import MarketState
from app.tradingview.bbands import bb50


class IPDAScoreCalculator:
    """
    Agrega el resultado de una lista ordenada de StrategyCondition en un score total
    y un dict `structure` (mismas claves que antes usaba calc_strategy_score, para
    no romper trade_journal.py/strategies.py). Si alguna condición `required` falla,
    vetea el score total a 0 (regla crítica IPDA), sin importar cuántos puntos hayan
    sumado el resto de condiciones.
    """

    def __init__(self, conditions: list[StrategyCondition]):
        self.conditions = conditions

    def calculate(self, market: MarketState) -> tuple[int, dict]:
        total = 0
        vetoed = False

        for condition in self.conditions:
            if condition.applies_to is not None and condition.applies_to != market.context.side:
                continue
            result = condition.evaluate(market)
            market.results[condition.key] = result
            if condition.required and not result.passed:
                vetoed = True
            total += result.score

        structure = {key: result.detail for key, result in market.results.items()}
        structure["side"] = market.context.side

        _, bb50_mid, _ = bb50(market.df["close"])
        structure["ema_value"] = float(bb50_mid.iloc[-1]) if bb50_mid is not None and not bb50_mid.empty else None

        if vetoed:
            total = 0

        return total, structure
