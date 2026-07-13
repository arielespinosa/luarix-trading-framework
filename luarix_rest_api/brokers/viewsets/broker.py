from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from brokers.models import Broker
from brokers.serializers.broker import BrokerSerializer
from core.viewsets.mixins import ProtectedDestroyMixin


class BrokerViewSet(ProtectedDestroyMixin, viewsets.ModelViewSet):
    """Catálogo compartido (NO scoped por owner) — mismo criterio de permisos
    que el resto del proyecto hoy (sin precedente admin-only)."""

    queryset = Broker.objects.all()
    serializer_class = BrokerSerializer
    permission_classes = [IsAuthenticated]
