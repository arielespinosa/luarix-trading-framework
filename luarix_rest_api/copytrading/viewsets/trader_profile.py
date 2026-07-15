from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from copytrading.models import TraderProfile
from copytrading.serializers.trader_profile import TraderProfileSerializer


class TraderProfileViewSet(viewsets.ModelViewSet):
    """Lectura pública (directorio/leaderboard), escritura solo del dueño."""

    queryset = TraderProfile.objects.all()
    serializer_class = TraderProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = TraderProfile.objects.all()
        if self.action in ("update", "partial_update", "destroy"):
            return qs.filter(owner=self.request.user)
        return qs

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    @action(detail=False, methods=["get"])
    def me(self, request):
        profile = TraderProfile.objects.filter(owner=request.user).first()
        if profile is None:
            return Response(status=404)
        return Response(self.get_serializer(profile).data)
