from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from brokers.models import Fill
from brokers.serializers.fill import FillSerializer


class FillViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura. Fill no tiene `owner` propio (no es OwnedModel) --
    ownership se deriva de `order.owner`."""

    serializer_class = FillSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["order"]

    def get_queryset(self):
        return Fill.objects.filter(order__owner=self.request.user).select_related("order")
