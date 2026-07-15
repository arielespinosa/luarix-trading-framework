from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from brokers.models import Order
from brokers.serializers.order import OrderSerializer


class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura -- Order la genera el motor de ejecución, no el usuario
    vía API."""

    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["broker_account", "symbol", "status"]

    def get_queryset(self):
        return Order.objects.filter(owner=self.request.user).select_related("broker_account")
