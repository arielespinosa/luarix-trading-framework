from rest_framework.routers import DefaultRouter

from strategies.viewsets import StrategyViewSet

router = DefaultRouter()
router.register("strategies", StrategyViewSet, basename="strategy")

urlpatterns = router.urls
