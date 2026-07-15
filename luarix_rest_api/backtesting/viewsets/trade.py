from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from backtesting.models import Trade, TradeEvent
from backtesting.serializers.trade import TradeEventSerializer, TradeSerializer


class TradeViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura — Trade se crea únicamente al final de un backtest
    (PaperBacktestRunner._persist_results), no vía API."""

    serializer_class = TradeSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["backtest_run"]

    def get_queryset(self):
        return Trade.objects.filter(backtest_run__owner=self.request.user).select_related("entry_node")


class TradeEventViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura — mismo criterio que TradeViewSet."""

    serializer_class = TradeEventSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["trade", "event_type"]

    def get_queryset(self):
        return TradeEvent.objects.filter(trade__backtest_run__owner=self.request.user).select_related("trade")
