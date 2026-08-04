"""
types.py

Data structures used by the LuxAlgo Smart Money Concepts algorithm.

This module is a 1:1 semantic translation of the Pine Script user-defined
types (UDTs). It contains NO algorithmic logic.

The objective is that every other module manipulates these structures
instead of using global mutable variables as Pine does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, List
import math

import pandas as pd


# ==========================================================
# ENUMS
# ==========================================================

class PivotType(Enum):
    HIGH = "high"
    LOW = "low"


class Trend(Enum):
    BEARISH = -1
    BULLISH = 1


class StructureType(Enum):
    BOS = "BOS"
    CHOCH = "CHoCH"


class SwingType(Enum):
    HH = "HH"
    HL = "HL"
    LH = "LH"
    LL = "LL"


class Direction(Enum):
    BULLISH = 1
    BEARISH = -1


# ==========================================================
# PIVOT
# Pine UDT: pivot
#   currentLevel  → level
#   lastLevel     → previous_level
#   crossed       → crossed
#   barTime       → timestamp
#   barIndex      → bar_index
# ==========================================================

@dataclass
class Pivot:
    """
    Pine type: pivot

    Represents a pivot level that can later be broken
    producing BOS or CHoCH.
    """

    level: float = math.nan

    previous_level: float = math.nan

    crossed: bool = False

    bar_index: int = -1

    timestamp: Optional[int] = None

    swing_type: Optional[SwingType] = None


# ==========================================================
# ORDER BLOCK
# Pine UDT: orderBlock
#   barHigh  → top
#   barLow   → bottom
#   barTime  → timestamp
#   bias     → direction (BULLISH=1 / BEARISH=-1)
# ==========================================================

@dataclass
class OrderBlock:
    top: float
    bottom: float
    timestamp: Any          # pd.Timestamp of the OB bar (or int fallback)
    bar_index: int
    direction: int  # BULLISH(1) or BEARISH(-1)
    mitigated: bool = False

    @property
    def trend(self):
        match self.direction:
            case 1:
                return Trend.BULLISH
            case -1:
                return Trend.BEARISH
            case _:
                raise ValueError("No valid direction value")


# ==========================================================
# FAIR VALUE GAP
# Pine UDT: fairValueGap
#   top    → top
#   bottom → bottom
#   bias   → direction
# ==========================================================

@dataclass
class FairValueGap:

    top: float

    bottom: float

    direction: int  # BULLISH(1) or BEARISH(-1)

    left_index: int

    right_index: int

    filled: bool = False

    left_time: Optional[Any] = None   # pd.Timestamp of the left (middle) bar


# ==========================================================
# EQUAL HIGHS / LOWS
# ==========================================================

@dataclass
class EqualLevel:

    first_index: int

    second_index: int

    price: float

    bullish: bool  # True = EQL, False = EQH

    first_time: Optional[Any] = None   # pd.Timestamp of first pivot bar

    second_time: Optional[Any] = None  # pd.Timestamp of second pivot bar

    c1: Optional[Any] = None   # pd.Timestamp of first pivot bar

    c2: Optional[Any] = None 

# ==========================================================
# TRAILING EXTREMES
# Pine UDT: trailingExtremes
#   top            → highest
#   bottom         → lowest
#   lastTopTime    → highest_timestamp
#   lastBottomTime → lowest_timestamp
#   barTime        → last_pivot_timestamp
#   barIndex       → last_pivot_index
# ==========================================================

@dataclass
class TrailingExtremes:

    highest: float = float("-inf")

    lowest: float = float("inf")

    highest_index: int = -1

    lowest_index: int = -1

    highest_timestamp: Optional[int] = None

    lowest_timestamp: Optional[int] = None

    last_pivot_timestamp: Optional[int] = None

    last_pivot_index: int = -1


# ==========================================================
# TREND ZONE
# Equivalent to Pine's "Color Candles" feature:
#   candleColor = internalTrend.bias == BULLISH ? bullishColor : bearishColor
# Each zone spans [start_index, end_index] (both inclusive).
# ==========================================================

@dataclass
class TrendZone:
    """
    A contiguous block of bars sharing the same internal trend direction.
    Maps directly to the candle coloring Pine does with internalTrend.bias.
    """

    start_index: int

    end_index: int

    direction: Direction

    start_time: Optional[Any] = None  # pd.Timestamp of start bar

    end_time: Optional[Any] = None    # pd.Timestamp of end bar


# ==========================================================
# STRUCTURE EVENT
# ==========================================================

@dataclass
class StructureEvent:

    structure: StructureType

    direction: Direction

    pivot: Pivot

    broken_index: int

    broken_price: float

    internal: bool = False

    c1: Optional[Any] = None  # pd.Timestamp of the break bar

    c2: Optional[Any] = None  # pd.Timestamp of the break bar

    broken_time: Optional[Any] = None  # pd.Timestamp of the break bar


# ==========================================================
# ALERT FLAGS
# Pine UDT: alerts
# ==========================================================

@dataclass
class AlertFlags:

    internal_bullish_bos: bool = False
    internal_bearish_bos: bool = False
    internal_bullish_choch: bool = False
    internal_bearish_choch: bool = False

    swing_bullish_bos: bool = False
    swing_bearish_bos: bool = False
    swing_bullish_choch: bool = False
    swing_bearish_choch: bool = False

    internal_bullish_ob: bool = False
    internal_bearish_ob: bool = False
    swing_bullish_ob: bool = False
    swing_bearish_ob: bool = False

    equal_highs: bool = False
    equal_lows: bool = False

    bullish_fvg: bool = False
    bearish_fvg: bool = False


# ==========================================================
# SMC INDICATOR CONFIG
# Mirrors Pine Script input.* parameters
# ==========================================================

@dataclass
class SMCConfig:
    """
    Configuration equivalent to TradingView indicator inputs.
    Defaults match the Pine Script defaults.
    """

    # Swing structure detection window (swingsLengthInput)
    swing_length: int = 50

    # Internal structure detection window — fixed at 5 in Pine
    internal_length: int = 5

    # Equal highs/lows detection window (equalHighsLowsLengthInput)
    equal_length: int = 3

    # ATR multiplier threshold for equal H/L (equalHighsLowsThresholdInput)
    equal_threshold: float = 0.1

    # Order block filter method: "Atr" | "Cumulative Mean Range"
    ob_filter: str = "Atr"

    # Order block mitigation: "High/Low" | "Close"
    ob_mitigation: str = "High/Low"

    # Internal structure confluence filter (internalFilterConfluenceInput)
    confluence_filter: bool = False

    # Max swing order blocks to track (swingOrderBlocksSizeInput)
    max_swing_obs: int = 5

    # Max internal order blocks to track (internalOrderBlocksSizeInput)
    max_internal_obs: int = 5

    # Enable fair value gap detection (showFairValueGapsInput)
    detect_fvg: bool = False

    # Enable equal highs/lows detection (showEqualHighsLowsInput)
    detect_equal_hl: bool = True

    # Enable trailing extremes / strong-weak H/L
    detect_trailing: bool = True


# ==========================================================
# SMC RESULT
# Output of SMCIndicator.run()
# ==========================================================

@dataclass
class SMCResult:
    """
    Output produced by SMCIndicator.run().

    structure_events      — chronological list of all BOS/CHoCH detected
    swing_order_blocks    — swing OBs active at end of data (unmitigated)
    internal_order_blocks — internal OBs active at end of data
    fair_value_gaps       — FVGs active at end of data (unfilled)
    equal_highs           — all EQH detected
    equal_lows            — all EQL detected
    trailing              — final trailing swing extremes state
    trends                — contiguous internal trend zones (equiv. to Color Candles)
    signals               — per-bar DataFrame with all signals
    """

    structure_events: List[StructureEvent] = field(default_factory=list)

    swing_order_blocks: List[OrderBlock] = field(default_factory=list)

    internal_order_blocks: List[OrderBlock] = field(default_factory=list)

    fair_value_gaps: List[FairValueGap] = field(default_factory=list)

    equal_highs: List[EqualLevel] = field(default_factory=list)

    equal_lows: List[EqualLevel] = field(default_factory=list)

    trailing: TrailingExtremes = field(default_factory=TrailingExtremes)

    trends: List[TrendZone] = field(default_factory=list)

    signals: Optional[pd.DataFrame] = None
