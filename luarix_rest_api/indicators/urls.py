from django.urls import path
from rest_framework.routers import DefaultRouter

from indicators.compute.views import (
    AtrComputeView,
    Bb50ComputeView,
    BosChochComputeView,
    ConsolidationComputeView,
    DemandZoneComputeView,
    DivergenceComputeView,
    EmaComputeView,
    EqualHighComputeView,
    EqualLowComputeView,
    ExpansionComputeView,
    FairValueGapsComputeView,
    FractalComputeView,
    HhComputeView,
    HlComputeView,
    IndicatorCatalogView,
    LhComputeView,
    LiquiditySweepComputeView,
    LlComputeView,
    OrderBlocksComputeView,
    RsiComputeView,
    StochasticComputeView,
    SwingsComputeView,
)
from indicators.viewsets import (
    EqualLevelViewSet,
    FairValueGapViewSet,
    FractalViewSet,
    LiquiditySweepViewSet,
    OrderBlockViewSet,
    StructureEventViewSet,
    SwingViewSet,
)

router = DefaultRouter()
router.register("indicators/fractals", FractalViewSet, basename="fractal")
router.register("indicators/swings", SwingViewSet, basename="swing")
router.register("indicators/structure-events", StructureEventViewSet, basename="structure-event")
router.register("indicators/order-blocks", OrderBlockViewSet, basename="order-block")
router.register("indicators/liquidity-sweeps", LiquiditySweepViewSet, basename="liquidity-sweep")
router.register("indicators/fair-value-gaps", FairValueGapViewSet, basename="fair-value-gap")
router.register("indicators/equal-levels", EqualLevelViewSet, basename="equal-level")

# Namespace separado a propósito de las rutas persistidas de arriba (esas
# solo leen lo que un WorkflowRun ya detectó; estas calculan on-demand sobre
# cualquier rango de fechas, reemplazando a fastapi_server -- ver
# docs/plans/bugs.md).
compute_urlpatterns = [
    path("indicators/catalog/<str:group>/", IndicatorCatalogView.as_view(), name="indicator-catalog"),
    path("indicators/compute/swings/", SwingsComputeView.as_view(), name="compute-swings"),
    path("indicators/compute/bos-choch/", BosChochComputeView.as_view(), name="compute-bos-choch"),
    path("indicators/compute/order-blocks/", OrderBlocksComputeView.as_view(), name="compute-order-blocks"),
    path("indicators/compute/liquidity-sweeps/", LiquiditySweepComputeView.as_view(), name="compute-liquidity-sweeps"),
    path("indicators/compute/fair-value-gaps/", FairValueGapsComputeView.as_view(), name="compute-fair-value-gaps"),
    path("indicators/compute/fractals/", FractalComputeView.as_view(), name="compute-fractals"),
    path("indicators/compute/bb50/", Bb50ComputeView.as_view(), name="compute-bb50"),
    path("indicators/compute/stochastic/", StochasticComputeView.as_view(), name="compute-stochastic"),
    path("indicators/compute/divergence/", DivergenceComputeView.as_view(), name="compute-divergence"),
    path("indicators/compute/ema/", EmaComputeView.as_view(), name="compute-ema"),
    path("indicators/compute/rsi/", RsiComputeView.as_view(), name="compute-rsi"),
    path("indicators/compute/atr/", AtrComputeView.as_view(), name="compute-atr"),
    path("indicators/compute/equal-high/", EqualHighComputeView.as_view(), name="compute-equal-high"),
    path("indicators/compute/equal-low/", EqualLowComputeView.as_view(), name="compute-equal-low"),
    path("indicators/compute/demand-zone/", DemandZoneComputeView.as_view(), name="compute-demand-zone"),
    path("indicators/compute/hh/", HhComputeView.as_view(), name="compute-hh"),
    path("indicators/compute/ll/", LlComputeView.as_view(), name="compute-ll"),
    path("indicators/compute/hl/", HlComputeView.as_view(), name="compute-hl"),
    path("indicators/compute/lh/", LhComputeView.as_view(), name="compute-lh"),
    path("indicators/compute/expansion/", ExpansionComputeView.as_view(), name="compute-expansion"),
    path("indicators/compute/consolidation/", ConsolidationComputeView.as_view(), name="compute-consolidation"),
]

urlpatterns = router.urls + compute_urlpatterns
