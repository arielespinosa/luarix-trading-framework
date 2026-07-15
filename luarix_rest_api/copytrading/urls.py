from rest_framework.routers import DefaultRouter

from copytrading.viewsets import CopyAllocationViewSet, FollowViewSet, TraderProfileViewSet

router = DefaultRouter()
router.register("copy-trading/traders", TraderProfileViewSet, basename="trader-profile")
router.register("copy-trading/follows", FollowViewSet, basename="follow")
router.register("copy-trading/copy-allocations", CopyAllocationViewSet, basename="copy-allocation")

urlpatterns = router.urls
