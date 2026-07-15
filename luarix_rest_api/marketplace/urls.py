from rest_framework.routers import DefaultRouter

from marketplace.viewsets import (
    MarketplaceListingViewSet,
    MarketplaceReviewViewSet,
    MarketplaceSubscriptionViewSet,
)

router = DefaultRouter()
router.register("marketplace/listings", MarketplaceListingViewSet, basename="marketplace-listing")
router.register("marketplace/reviews", MarketplaceReviewViewSet, basename="marketplace-review")
router.register("marketplace/subscriptions", MarketplaceSubscriptionViewSet, basename="marketplace-subscription")

urlpatterns = router.urls
