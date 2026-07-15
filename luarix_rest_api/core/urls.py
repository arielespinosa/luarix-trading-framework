from rest_framework.routers import DefaultRouter

from core.viewsets import InstrumentViewSet, WatchlistItemViewSet

router = DefaultRouter()
router.register("instruments", InstrumentViewSet, basename="instrument")
router.register("watchlist", WatchlistItemViewSet, basename="watchlist-item")

urlpatterns = router.urls
