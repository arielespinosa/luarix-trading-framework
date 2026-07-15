from rest_framework import serializers

from security.models import NotificationPreference


class NotificationPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationPreference
        fields = ["id", "channel", "setting_key", "enabled"]
        read_only_fields = ["id"]
