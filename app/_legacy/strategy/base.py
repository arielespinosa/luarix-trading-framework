from __future__ import annotations

from abc import ABC, abstractmethod

from app.core.models.signals import Side
from app.strategy.types import ConditionResult, MarketState


class StrategyCondition(ABC):
    """
    Una condición de la estrategia IPDA de Luis. Cada subclase encapsula una sola
    regla (barrida de liquidez, order block, divergencia, etc.), su peso en el score
    y a qué lado (BUY/SELL) aplica — análogo a un field de un serializer de Django,
    donde cada field valida su propia porción del dato.
    """

    key: str
    score: int = 0
    required: bool = False
    applies_to: Side | None = None

    @abstractmethod
    def evaluate(self, market: MarketState) -> ConditionResult: ...
