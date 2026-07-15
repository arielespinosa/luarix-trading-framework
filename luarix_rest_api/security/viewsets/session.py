from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from security.serializers.session import SessionSerializer


class SessionViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """"Sesiones activas" = refresh tokens JWT no blacklisteados del usuario.
    No hay forma confiable de saber cuál es "este dispositivo" (solo se
    trackean refresh tokens, no el access token en uso) -- no se expone
    ningún flag de "current device", ver docs/plans."""

    serializer_class = SessionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            OutstandingToken.objects.filter(user=self.request.user, blacklistedtoken__isnull=True)
            .order_by("-created_at")
        )

    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        token = self.get_object()
        BlacklistedToken.objects.get_or_create(token=token)
        return Response(status=204)
