from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from brokers.models import BrokerAccount
from brokers.serializers import BrokerAccountSerializer


class BrokerAccountViewSet(viewsets.ModelViewSet):
    serializer_class = BrokerAccountSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BrokerAccount.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
