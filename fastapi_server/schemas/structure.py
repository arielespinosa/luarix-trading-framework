from pandas_luarix._core.enums import ObMitigation, VolatilityMethod, EqualLevelMethod

from fastapi_server.schemas.common import OHLCVRequestBase


class SwingsRequest(OHLCVRequestBase):
    length: int = 50


class SwingHighRequest(OHLCVRequestBase):
    length: int = 50
    include_mitigated: bool = False


class SwingLowRequest(OHLCVRequestBase):
    length: int = 50
    include_mitigated: bool = False


class EqualHighRequest(OHLCVRequestBase):
    length: int = 3
    method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT
    equal_threshold: float = 0.1
    atr_period: int = 200
    tolerance_pct: float = 0.003
    include_mitigated: bool = False


class EqualLowRequest(OHLCVRequestBase):
    length: int = 3
    method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT
    equal_threshold: float = 0.1
    atr_period: int = 200
    tolerance_pct: float = 0.003
    include_mitigated: bool = False


class EqualHighLowRequest(OHLCVRequestBase):
    length: int = 3
    method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT
    equal_threshold: float = 0.1
    atr_period: int = 200
    tolerance_pct: float = 0.003
    include_mitigated: bool = False


class BosChochRequest(OHLCVRequestBase):
    length: int = 50
    confluence_filter: bool = False


class BullishOrderBlockRequest(OHLCVRequestBase):
    length: int = 50
    ob_mitigation: ObMitigation = ObMitigation.HIGH_LOW
    atr_period: int = 200
    high_vol_multiplier: float = 2.0
    volatility_method: VolatilityMethod = VolatilityMethod.ATR
    confluence_filter: bool = False
    include_mitigated: bool = False


class BearishOrderBlockRequest(OHLCVRequestBase):
    length: int = 50
    ob_mitigation: ObMitigation = ObMitigation.HIGH_LOW
    atr_period: int = 200
    high_vol_multiplier: float = 2.0
    volatility_method: VolatilityMethod = VolatilityMethod.ATR
    confluence_filter: bool = False
    include_mitigated: bool = False


class OrderBlocksRequest(OHLCVRequestBase):
    length: int = 50
    ob_mitigation: ObMitigation = ObMitigation.HIGH_LOW
    atr_period: int = 200
    high_vol_multiplier: float = 2.0
    volatility_method: VolatilityMethod = VolatilityMethod.ATR
    confluence_filter: bool = False
    include_mitigated: bool = False


class BB50Request(OHLCVRequestBase):
    length: int = 50
    std: float = 2.0


class StochasticOscillatorRequest(OHLCVRequestBase):
    length: int = 14
    d_length: int = 3
    upper_trigger: float = 80.0
    lower_trigger: float = 20.0
