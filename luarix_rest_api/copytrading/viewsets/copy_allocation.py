from django.utils import timezone
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from copytrading.models import CopyAllocation, CopyAllocationStatusChoices
from copytrading.serializers.copy_allocation import CopyAllocationSerializer


class CopyAllocationViewSet(viewsets.ModelViewSet):
    """Owner-scoped estándar. "Stop" = PATCH {"status": "STOPPED"} --
    `stopped_at` se autocompleta en esa transición."""

    serializer_class = CopyAllocationSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ["trader", "status"]

    def get_queryset(self):
        return CopyAllocation.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    def perform_update(self, serializer):
        if serializer.validated_data.get("status") == CopyAllocationStatusChoices.STOPPED:
            serializer.save(stopped_at=timezone.now())
        else:
            serializer.save()
