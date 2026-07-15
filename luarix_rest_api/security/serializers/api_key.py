from rest_framework import serializers

from security.models import PersonalApiKey


class PersonalApiKeySerializer(serializers.ModelSerializer):
    class Meta:
        model = PersonalApiKey
        fields = ["id", "label", "key_prefix", "scopes", "last_used_at", "created_at"]
        read_only_fields = ["id", "key_prefix", "last_used_at", "created_at"]
