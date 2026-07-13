from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from core.models import Instrument
from core.serializers.instrument import InstrumentSerializer
from core.viewsets.mixins import ProtectedDestroyMixin


class InstrumentViewSet(ProtectedDestroyMixin, viewsets.ModelViewSet):
    """Catálogo compartido (NO scoped por owner) — mismo criterio de permisos
    que el resto del proyecto hoy (sin precedente admin-only)."""

    queryset = Instrument.objects.all()
    serializer_class = InstrumentSerializer
    permission_classes = [IsAuthenticated]
