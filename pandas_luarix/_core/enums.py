from enum import Enum


class EqualLevelMethod(str, Enum):
    ATR_PIVOT = "atr_pivot"
    PCT_RANGE = "pct_range"


class ObMitigation(str, Enum):
    CLOSE = "close"
    HIGH_LOW = "high_low"


class VolatilityMethod(str, Enum):
    ATR = "atr"
    CUMULATIVE_MEAN_RANGE = "cumulative_mean_range"


class LiquidityLevels(str, Enum):
    SWINGS = "swings"
    EQUAL_HIGH_LOW = "equal_high_low"
    BOTH = "both"
