from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from core.models import WatchlistItem
from core.serializers.watchlist import WatchlistItemSerializer


class WatchlistItemViewSet(viewsets.ModelViewSet):
    """Owner-scoped, solo agregar/quitar -- no tiene sentido editar un item
    de watchlist, solo crearlo o borrarlo."""

    serializer_class = WatchlistItemSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return WatchlistItem.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
