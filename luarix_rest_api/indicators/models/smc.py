from django.db import models

from core.choices import DirectionChoices
from core.models import OwnedModel, TimestampedModel
from indicators.models.base import IndicatorElementBase


class ObMitigationChoices(models.TextChoices):
    """Mirror de pandas_luarix._core.enums.ObMitigation (valores en minúscula)."""

    CLOSE = "close", "Close"
    HIGH_LOW = "high_low", "High/Low"


class VolatilityMethodChoices(models.TextChoices):
    ATR = "atr", "ATR"
    CUMULATIVE_MEAN_RANGE = "cumulative_mean_range", "Cumulative Mean Range"


class EqualLevelMethodChoices(models.TextChoices):
    ATR_PIVOT = "atr_pivot", "ATR Pivot"
    PCT_RANGE = "pct_range", "Pct Range"


class LiquidityLevelsChoices(models.TextChoices):
    SWINGS = "swings", "Swings"
    EQUAL_HIGH_LOW = "equal_high_low", "Equal High/Low"
    BOTH = "both", "Both"


class SwingTypeChoices(models.TextChoices):
    HH = "HH", "Higher High"
    HL = "HL", "Higher Low"
    LH = "LH", "Lower High"
    LL = "LL", "Lower Low"


class StructureTypeChoices(models.TextChoices):
    BOS = "BOS", "Break of Structure"
    CHOCH = "CHoCH", "Change of Character"


class SwingConfig(OwnedModel, TimestampedModel):
    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=50)
    include_mitigated = models.BooleanField(default=False)

    def __str__(self):
        return self.name or f"SwingConfig(length={self.length})"


class Swing(IndicatorElementBase):
    """Mirror de Pivot (app/tradingview/types.py). `previous_level`/
    `swing_type` no tienen fuente en el motor real (pandas_luarix, que no
    clasifica HH/HL/LH/LL) — se derivan en workflows/execution/
    indicator_persistence.py consultando el Swing anterior del mismo lado ya
    persistido; quedan en None para el primer swing de ese lado."""

    level = models.FloatField()
    previous_level = models.FloatField(null=True, blank=True)
    crossed = models.BooleanField(default=False)
    bar_index = models.IntegerField()
    timestamp = models.DateTimeField(null=True, blank=True)
    swing_type = models.CharField(max_length=2, choices=SwingTypeChoices.choices, null=True, blank=True)
    # Discriminador confiable high/low (swing_type puede quedar None) — ver
    # docstring de arriba y indicator_persistence.py.
    is_high = models.BooleanField(null=True, blank=True)
    config = models.ForeignKey(SwingConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="swings")

    class Meta(IndicatorElementBase.Meta):
        unique_together = [("detection_run", "timestamp", "is_high")]

    def __str__(self):
        return f"Swing({self.swing_type}@{self.level})"


class StructureConfig(OwnedModel, TimestampedModel):
    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=50)
    confluence_filter = models.BooleanField(default=False)

    def __str__(self):
        return self.name or f"StructureConfig(length={self.length})"


class StructureEvent(IndicatorElementBase):
    """Mirror de StructureEvent (BOS/CHoCH), app/tradingview/types.py."""

    structure = models.CharField(max_length=5, choices=StructureTypeChoices.choices)
    direction = models.IntegerField(choices=DirectionChoices.choices)
    pivot = models.ForeignKey(Swing, null=True, blank=True, on_delete=models.SET_NULL, related_name="structure_events")
    broken_index = models.IntegerField()
    broken_price = models.FloatField()
    internal = models.BooleanField(default=False)
    broken_time = models.DateTimeField(null=True, blank=True)
    config = models.ForeignKey(StructureConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="structure_events")

    class Meta(IndicatorElementBase.Meta):
        unique_together = [("detection_run", "broken_time", "direction")]

    def __str__(self):
        return f"{self.structure}@{self.broken_price}"


class OrderBlockConfig(OwnedModel, TimestampedModel):
    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=50)
    ob_mitigation = models.CharField(max_length=16, choices=ObMitigationChoices.choices, default=ObMitigationChoices.HIGH_LOW)
    atr_period = models.IntegerField(default=200)
    high_vol_multiplier = models.FloatField(default=2.0)
    volatility_method = models.CharField(max_length=24, choices=VolatilityMethodChoices.choices, default=VolatilityMethodChoices.ATR)
    confluence_filter = models.BooleanField(default=False)
    include_mitigated = models.BooleanField(default=False)

    def __str__(self):
        return self.name or f"OrderBlockConfig(length={self.length})"


class OrderBlock(IndicatorElementBase):
    """Mirror de OrderBlock (app/tradingview/types.py)."""

    top = models.FloatField()
    bottom = models.FloatField()
    timestamp = models.DateTimeField(null=True, blank=True)
    bar_index = models.IntegerField()
    direction = models.IntegerField(choices=DirectionChoices.choices)
    mitigated = models.BooleanField(default=False)
    config = models.ForeignKey(OrderBlockConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="order_blocks")

    class Meta(IndicatorElementBase.Meta):
        unique_together = [("detection_run", "timestamp")]

    def __str__(self):
        return f"OrderBlock({self.top}/{self.bottom})"


class LiquiditySweepConfig(OwnedModel, TimestampedModel):
    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=50)
    levels = models.CharField(max_length=16, choices=LiquidityLevelsChoices.choices, default=LiquidityLevelsChoices.SWINGS)
    method = models.CharField(max_length=16, choices=EqualLevelMethodChoices.choices, default=EqualLevelMethodChoices.ATR_PIVOT)
    equal_threshold = models.FloatField(default=0.1)
    atr_period = models.IntegerField(default=200)
    tolerance_pct = models.FloatField(default=0.003)
    max_confirmation_bars = models.IntegerField(default=1)

    def __str__(self):
        return self.name or f"LiquiditySweepConfig(length={self.length})"


class SweptLevelTypeChoices(models.TextChoices):
    """Set cerrado confirmado contra el motor real (pandas_luarix.smc.accessor.SMCAccessor.liquidity_sweep)."""

    SWING_HIGH = "swing_high", "Swing High"
    SWING_LOW = "swing_low", "Swing Low"
    EQUAL_HIGH = "equal_high", "Equal High"
    EQUAL_LOW = "equal_low", "Equal Low"


class LiquiditySweep(IndicatorElementBase):
    swept_level = models.FloatField()
    swept_level_type = models.CharField(max_length=16, choices=SweptLevelTypeChoices.choices)
    direction = models.IntegerField(choices=DirectionChoices.choices)
    bar_index = models.IntegerField()
    timestamp = models.DateTimeField(null=True, blank=True)
    config = models.ForeignKey(LiquiditySweepConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="liquidity_sweeps")

    class Meta(IndicatorElementBase.Meta):
        unique_together = [("detection_run", "timestamp", "direction", "swept_level_type")]

    def __str__(self):
        return f"LiquiditySweep({self.swept_level_type}@{self.swept_level})"


class FairValueGapConfig(OwnedModel, TimestampedModel):
    name = models.CharField(max_length=64, blank=True)
    min_gap_atr_multiple = models.FloatField(default=0.0)
    atr_period = models.IntegerField(default=200)
    include_filled = models.BooleanField(default=False)

    def __str__(self):
        return self.name or f"FairValueGapConfig(atr_period={self.atr_period})"


class FairValueGap(IndicatorElementBase):
    """Mirror de FairValueGap (app/tradingview/types.py)."""

    top = models.FloatField()
    bottom = models.FloatField()
    direction = models.IntegerField(choices=DirectionChoices.choices)
    left_index = models.IntegerField()
    right_index = models.IntegerField()
    filled = models.BooleanField(default=False)
    left_time = models.DateTimeField(null=True, blank=True)
    config = models.ForeignKey(FairValueGapConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="fair_value_gaps")

    class Meta(IndicatorElementBase.Meta):
        unique_together = [("detection_run", "left_time", "direction")]

    def __str__(self):
        return f"FVG({self.top}/{self.bottom})"


class EqualLevelConfig(OwnedModel, TimestampedModel):
    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=3)
    method = models.CharField(max_length=16, choices=EqualLevelMethodChoices.choices, default=EqualLevelMethodChoices.ATR_PIVOT)
    equal_threshold = models.FloatField(default=0.1)
    atr_period = models.IntegerField(default=200)
    tolerance_pct = models.FloatField(default=0.003)
    include_mitigated = models.BooleanField(default=False)

    def __str__(self):
        return self.name or f"EqualLevelConfig(length={self.length})"


class EqualLevel(IndicatorElementBase):
    """Mirror de EqualLevel (app/tradingview/types.py)."""

    first_index = models.IntegerField()
    second_index = models.IntegerField()
    price = models.FloatField()
    bullish = models.BooleanField()
    first_time = models.DateTimeField(null=True, blank=True)
    second_time = models.DateTimeField(null=True, blank=True)
    mitigated = models.BooleanField(default=False)
    config = models.ForeignKey(EqualLevelConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="equal_levels")

    class Meta(IndicatorElementBase.Meta):
        unique_together = [("detection_run", "first_time", "second_time")]

    def __str__(self):
        return f"EqualLevel({'EQL' if self.bullish else 'EQH'}@{self.price})"


class SwingFractalConfig(OwnedModel, TimestampedModel):
    """Config para el fractal técnico basado en swings (df.smc.fractal). Distinto
    del Fractal marcado manualmente por Luis, que vive en la app strategies."""

    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=5)
    include_mitigated = models.BooleanField(default=False)

    def __str__(self):
        return self.name or f"SwingFractalConfig(length={self.length})"


class SwingFractal(IndicatorElementBase):
    """Caja de fractal técnico (df.smc.fractal) — NO confundir con Fractal
    (el fractal institucional/IPDA, un rango macro, no una caja de 1 barra)."""

    top = models.FloatField()
    bottom = models.FloatField()
    confirm_time = models.DateTimeField(null=True, blank=True)
    bar_index = models.IntegerField()
    direction = models.IntegerField(choices=DirectionChoices.choices)
    mitigated = models.BooleanField(default=False)
    config = models.ForeignKey(SwingFractalConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="swing_fractals")

    def __str__(self):
        return f"SwingFractal({self.top}/{self.bottom})"


class Fractal(IndicatorElementBase):
    """Fractal institucional/IPDA — un rango MACRO (high/low/trend), a
    diferencia de SwingFractal (patrón técnico automático de 1 barra,
    df.smc.fractal). Movido acá desde `strategies` (donde vivía como modelo
    propio, desconectado del resto de los elementos SMC) porque
    conceptualmente es un elemento de este mismo tipo (como EqualLevel/
    OrderBlock/FVG), solo que hoy SIEMPRE se crea con source=MANUAL — el
    algoritmo de detección automática todavía no existe (es un problema
    difícil), así que el usuario lo marca a mano para las estrategias que lo
    necesiten. Sin *Config emparejado a propósito: no hay parámetros de
    detección que configurar mientras no exista el algoritmo — se agrega el
    día que se implemente source=DETECTED para este elemento."""

    high = models.FloatField()
    low = models.FloatField()
    trend = models.IntegerField(choices=DirectionChoices.choices)
    start_time = models.DateTimeField()
    high_index = models.IntegerField(null=True, blank=True)
    low_index = models.IntegerField(null=True, blank=True)

    def __str__(self):
        return f"Fractal({self.high}/{self.low})"
