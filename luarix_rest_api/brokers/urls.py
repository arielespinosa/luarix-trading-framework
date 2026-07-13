from rest_framework.routers import DefaultRouter

from brokers.viewsets import BrokerAccountViewSet, BrokerViewSet

router = DefaultRouter()
router.register("brokers/accounts", BrokerAccountViewSet, basename="broker-account")
router.register("brokers", BrokerViewSet, basename="broker")

urlpatterns = router.urls
