from django.db.models import Q
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from marketplace.models import MarketplaceListing
from marketplace.serializers.listing import MarketplaceListingSerializer


class MarketplaceListingViewSet(viewsets.ModelViewSet):
    """Híbrido lectura-pública / escritura-propia -- precedente nuevo en
    este código (todo lo demás es o catálogo compartido de solo lectura, o
    completamente owner-scoped). list/retrieve devuelven listings
    publicados de cualquiera, o los propios (publicados o no); update/
    partial_update/destroy solo sobre los propios."""

    serializer_class = MarketplaceListingSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["category", "is_published", "slug"]

    def get_queryset(self):
        qs = MarketplaceListing.objects.all()
        if self.action in ("update", "partial_update", "destroy"):
            return qs.filter(owner=self.request.user)
        return qs.filter(Q(is_published=True) | Q(owner=self.request.user))

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
