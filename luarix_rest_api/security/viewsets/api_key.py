from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from security.models import PersonalApiKey
from security.serializers.api_key import PersonalApiKeySerializer


class PersonalApiKeyViewSet(viewsets.ModelViewSet):
    """Owner-scoped. Las keys son inmutables una vez creadas (sin PUT/PATCH)
    -- solo se pueden revocar (DELETE), igual que en la UI mock que esto
    reemplaza."""

    serializer_class = PersonalApiKeySerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return PersonalApiKey.objects.filter(owner=self.request.user)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        raw_key = PersonalApiKey.generate_raw_key()
        instance = serializer.save(
            owner=request.user,
            key_prefix=PersonalApiKey.prefix_for(raw_key),
            key_hash=PersonalApiKey.hash_key(raw_key),
        )

        data = self.get_serializer(instance).data
        data["raw_key"] = raw_key
        return Response(data, status=201)
