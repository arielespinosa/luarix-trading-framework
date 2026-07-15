from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from billing.models import Plan
from billing.serializers.plan import PlanSerializer


class PlanViewSet(viewsets.ReadOnlyModelViewSet):
    """Catálogo público de planes -- solo lectura."""

    queryset = Plan.objects.all()
    serializer_class = PlanSerializer
    permission_classes = [IsAuthenticated]
