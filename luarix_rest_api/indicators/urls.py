from django.urls import path
from rest_framework.routers import DefaultRouter

from indicators.compute.views import (
    Bb50ComputeView,
    BosChochComputeView,
    DivergenceComputeView,
    FairValueGapsComputeView,
    FractalComputeView,
    IndicatorCatalogView,
    LiquiditySweepComputeView,
    OrderBlocksComputeView,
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
]

urlpatterns = router.urls + compute_urlpatterns
