from pandas_luarix._core.enums import EqualLevelMethod, LiquidityLevels

from fastapi_server.schemas.common import OHLCVRequestBase


class LiquiditySweepRequest(OHLCVRequestBase):
    length: int = 50
    levels: LiquidityLevels = LiquidityLevels.SWINGS
    method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT
    equal_threshold: float = 0.1
    atr_period: int = 200
    tolerance_pct: float = 0.003
    max_confirmation_bars: int = 1


class FairValueGapsRequest(OHLCVRequestBase):
    min_gap_atr_multiple: float = 0.0
    atr_period: int = 200
    include_filled: bool = False


class FractalRequest(OHLCVRequestBase):
    length: int = 5
    include_mitigated: bool = False
