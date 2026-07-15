from pandas_luarix._core.enums import EqualLevelMethod, LiquidityLevels, ObMitigation, VolatilityMethod
from rest_framework import serializers


class OHLCVQuerySerializer(serializers.Serializer):
    """Campos comunes a todo endpoint de cómputo: de dónde y qué velas traer.
    Mismos nombres que fastapi_server/schemas/common.py::OHLCVRequestBase,
    salvo `provider` (ahí implícito=binance) -> acá `broker_account` (FK real
    del usuario, mismo patrón que CandleViewSet/BacktestRun)."""

    symbol = serializers.CharField()
    interval = serializers.CharField()
    start_date = serializers.DateTimeField()
    end_date = serializers.DateTimeField()
    broker_account = serializers.IntegerField()


class SwingsQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=50)


class BosChochQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=50)
    confluence_filter = serializers.BooleanField(default=False)


class OrderBlocksQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=50)
    ob_mitigation = serializers.ChoiceField(choices=[e.value for e in ObMitigation], default=ObMitigation.HIGH_LOW.value)
    atr_period = serializers.IntegerField(default=200)
    high_vol_multiplier = serializers.FloatField(default=2.0)
    volatility_method = serializers.ChoiceField(choices=[e.value for e in VolatilityMethod], default=VolatilityMethod.ATR.value)
    confluence_filter = serializers.BooleanField(default=False)
    include_mitigated = serializers.BooleanField(default=False)


class LiquiditySweepQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=50)
    levels = serializers.ChoiceField(choices=[e.value for e in LiquidityLevels], default=LiquidityLevels.SWINGS.value)
    method = serializers.ChoiceField(choices=[e.value for e in EqualLevelMethod], default=EqualLevelMethod.ATR_PIVOT.value)
    equal_threshold = serializers.FloatField(default=0.1)
    atr_period = serializers.IntegerField(default=200)
    tolerance_pct = serializers.FloatField(default=0.003)
    max_confirmation_bars = serializers.IntegerField(default=1)


class FairValueGapsQuerySerializer(OHLCVQuerySerializer):
    min_gap_atr_multiple = serializers.FloatField(default=0.0)
    atr_period = serializers.IntegerField(default=200)
    include_filled = serializers.BooleanField(default=False)


class FractalQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=5)
    include_mitigated = serializers.BooleanField(default=False)


class Bb50QuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=50)
    std = serializers.FloatField(default=2.0)


class StochasticQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=14)
    d_length = serializers.IntegerField(default=3)
    upper_trigger = serializers.FloatField(default=80.0)
    lower_trigger = serializers.FloatField(default=20.0)


class DivergenceQuerySerializer(OHLCVQuerySerializer):
    length = serializers.IntegerField(default=5)
    source = serializers.ChoiceField(choices=["slow_k", "fast_d"], default="slow_k")
    stochastic_length = serializers.IntegerField(default=14)
    stochastic_d_length = serializers.IntegerField(default=3)
