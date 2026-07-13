from rest_framework.routers import DefaultRouter

from indicators.viewsets import FractalViewSet

router = DefaultRouter()
router.register("indicators/fractals", FractalViewSet, basename="fractal")

urlpatterns = router.urls
