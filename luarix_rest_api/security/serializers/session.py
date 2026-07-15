from rest_framework import serializers
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken


class SessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutstandingToken
        # Nunca exponer `token` (el JWT crudo) al cliente.
        fields = ["id", "jti", "created_at", "expires_at"]
        read_only_fields = fields
