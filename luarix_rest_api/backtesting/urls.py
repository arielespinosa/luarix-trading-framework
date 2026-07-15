from rest_framework.routers import DefaultRouter

from backtesting.viewsets import BacktestRunViewSet, TradeEventViewSet, TradeViewSet

router = DefaultRouter()
router.register("backtesting/runs", BacktestRunViewSet, basename="backtest-run")
router.register("backtesting/trades", TradeViewSet, basename="trade")
router.register("backtesting/trade-events", TradeEventViewSet, basename="trade-event")

urlpatterns = router.urls
