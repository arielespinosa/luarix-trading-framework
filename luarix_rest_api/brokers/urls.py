from django.urls import path
from rest_framework.routers import DefaultRouter

from brokers.viewsets import BrokerAccountViewSet, BrokerViewSet, FillViewSet, OrderViewSet, PositionViewSet
from brokers.viewsets.catalog import IntervalCatalogView, ProviderCatalogView

router = DefaultRouter()
router.register("brokers/accounts", BrokerAccountViewSet, basename="broker-account")
router.register("positions", PositionViewSet, basename="position")
router.register("orders", OrderViewSet, basename="order")
router.register("fills", FillViewSet, basename="fill")
router.register("brokers", BrokerViewSet, basename="broker")

# Las rutas explícitas van ANTES que router.urls -- BrokerViewSet (ModelViewSet
# completo) registra un detail route "brokers/<pk>/" que si fuera primero
# capturaría "brokers/providers/" como pk="providers" (404) en vez de llegar
# a esta vista.
urlpatterns = [
    path("brokers/providers/", ProviderCatalogView.as_view(), name="broker-providers"),
    path("brokers/intervals/", IntervalCatalogView.as_view(), name="broker-intervals"),
] + router.urls
