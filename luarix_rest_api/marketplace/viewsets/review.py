from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from marketplace.models import MarketplaceReview
from marketplace.serializers.review import MarketplaceReviewSerializer


class MarketplaceReviewViewSet(viewsets.ModelViewSet):
    """Lectura pública (filtrable por `?listing=`), escritura solo del
    dueño de la reseña."""

    serializer_class = MarketplaceReviewSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["listing"]

    def get_queryset(self):
        qs = MarketplaceReview.objects.all()
        if self.action in ("update", "partial_update", "destroy"):
            return qs.filter(owner=self.request.user)
        return qs

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
