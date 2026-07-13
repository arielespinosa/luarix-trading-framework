from rest_framework import serializers

from brokers.models import BrokerAccount


class BrokerAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = BrokerAccount
        fields = [
            "id", "broker", "name", "api_key", "api_secret", "api_passphrase",
            "testnet", "extra_config", "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        extra_kwargs = {
            "api_key": {"write_only": True},
            "api_secret": {"write_only": True},
            "api_passphrase": {"write_only": True},
        }
