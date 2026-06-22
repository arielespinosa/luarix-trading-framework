
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import List

from app.tradingview.constants import BOS
from app.tradingview.types import EqualLevel, OrderBlock, StructureEvent, Trend, TrendZone


class StrategyPhase(Enum):
    WAIT_TREND = auto()
    WAIT_BOS = auto()
    WAIT_PULLBACK = auto()
    WAIT_OB = auto()
    WAIT_CONFIRMATION = auto()
    READY_TO_ENTER = auto()
    IN_POSITION = auto()
    COMPLETED = auto()


class EntryStatus(Enum):
    WAITING = "waiting"
    STARTED = "started"
    STOP_lOSS_BROKED = "stop_loss_broked"
    TAKED = "taked"


@dataclass
class Entry:
    start: datetime
    price: float
    stop_loss: float
    take_profit: float
    end: datetime | None = None
    status = EntryStatus.WAITING


@dataclass
class StrategyContext:
    start: datetime
    phase: StrategyPhase = StrategyPhase.WAIT_TREND
    trend: Trend | None = None
    
    annual_high: float | None = None
    annual_low: float | None = None
    semester_high: float | None = None
    semester_low: float | None = None
    
    bos: List[StructureEvent] = field(default_factory=list)    
    choch: List[StructureEvent] = field(default_factory=list)
    order_blocks: List[OrderBlock] = field(default_factory=list)

    #fair_value_gaps: List[FairValueGap] = field(default_factory=list)
    equal_highs: List[EqualLevel] = field(default_factory=list)
    equal_lows: List[EqualLevel] = field(default_factory=list)

    trend_zones = List[TrendZone] = field(default_factory=list)
    #primary_highs = 
    #primary_lows =

    entry_fisrt_30: Entry| None = None
    entry_40: Entry| None = None
    entry_lastt_30: Entry| None = None
