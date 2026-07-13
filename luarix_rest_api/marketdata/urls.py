from rest_framework.routers import DefaultRouter

from marketdata.viewsets import CandleViewSet

router = DefaultRouter()
router.register("marketdata/candles", CandleViewSet, basename="candle")

urlpatterns = router.urls
