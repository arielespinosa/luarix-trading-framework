from django.contrib import admin

from indicators.models import (
    BB50Config,
    DetectionRun,
    Divergence,
    DivergenceConfig,
    EqualLevel,
    EqualLevelConfig,
    FairValueGap,
    FairValueGapConfig,
    Fractal,
    LiquiditySweep,
    LiquiditySweepConfig,
    OrderBlock,
    OrderBlockConfig,
    StochasticConfig,
    StructureConfig,
    StructureEvent,
    Swing,
    SwingConfig,
    SwingFractal,
    SwingFractalConfig,
)

admin.site.register(DetectionRun)
admin.site.register(BB50Config)
admin.site.register(StochasticConfig)
admin.site.register(SwingConfig)
admin.site.register(Swing)
admin.site.register(StructureConfig)
admin.site.register(StructureEvent)
admin.site.register(OrderBlockConfig)
admin.site.register(OrderBlock)
admin.site.register(LiquiditySweepConfig)
admin.site.register(LiquiditySweep)
admin.site.register(FairValueGapConfig)
admin.site.register(FairValueGap)
admin.site.register(EqualLevelConfig)
admin.site.register(EqualLevel)
admin.site.register(SwingFractalConfig)
admin.site.register(SwingFractal)
admin.site.register(Fractal)
admin.site.register(DivergenceConfig)
admin.site.register(Divergence)
