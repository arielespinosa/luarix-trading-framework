from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from marketplace.models import MarketplaceSubscription
from marketplace.serializers.subscription import MarketplaceSubscriptionSerializer


class MarketplaceSubscriptionViewSet(viewsets.ModelViewSet):
    """Totalmente owner-scoped -- "mis suscripciones"."""

    serializer_class = MarketplaceSubscriptionSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["listing"]

    def get_queryset(self):
        return MarketplaceSubscription.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
