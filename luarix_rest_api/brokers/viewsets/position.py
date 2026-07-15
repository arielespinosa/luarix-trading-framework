from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from brokers.models import Position
from brokers.serializers.position import PositionSerializer


class PositionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura -- Position la genera el motor de ejecución, no el
    usuario vía API."""

    serializer_class = PositionSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["broker_account", "symbol", "closed"]

    def get_queryset(self):
        return Position.objects.filter(owner=self.request.user).select_related("broker_account")
