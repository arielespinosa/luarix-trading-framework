from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from indicators.models import Fractal
from indicators.serializers.fractal import FractalSerializer


class FractalViewSet(viewsets.ModelViewSet):
    serializer_class = FractalSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Fractal.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)
