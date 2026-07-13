from rest_framework.routers import DefaultRouter

from backtesting.viewsets import BacktestRunViewSet

router = DefaultRouter()
router.register("backtesting/runs", BacktestRunViewSet, basename="backtest-run")

urlpatterns = router.urls
