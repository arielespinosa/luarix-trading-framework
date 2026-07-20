from dataclasses import dataclass, field
from typing import Any
import pandas as pd
from app.core.models.market import Candle
from app.contexts import StrategyContext


@dataclass
class ConditionResult:
    passed: bool
    score: int = 0
    detail: Any = None


@dataclass
class MarketState:
    tick: Candle
    df: pd.DataFrame
    context: StrategyContext
    results: dict[str, ConditionResult] = field(default_factory=dict)
