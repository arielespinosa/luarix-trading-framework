from django.db.models.deletion import ProtectedError
from rest_framework import status
from rest_framework.response import Response


class ProtectedDestroyMixin:
    """Traduce un intento de borrar una fila de catálogo todavía referenciada
    (on_delete=PROTECT) en un 409 claro, en vez de dejar que DRF devuelva un
    500 crudo de ProtectedError sin manejar."""

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {"detail": "No se puede borrar: está en uso."}, status=status.HTTP_409_CONFLICT
            )
