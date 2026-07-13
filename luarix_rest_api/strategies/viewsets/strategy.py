from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from strategies.models import Strategy
from strategies.serializers import StrategySerializer


class StrategyViewSet(viewsets.ModelViewSet):
    serializer_class = StrategySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Strategy.objects.filter(owner=self.request.user).select_related("workflow_graph")

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
