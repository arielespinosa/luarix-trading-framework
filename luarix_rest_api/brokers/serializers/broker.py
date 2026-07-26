from rest_framework import serializers

from brokers.models import Broker


class BrokerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Broker
        fields = ["code", "label", "is_active", "requires_passphrase", "supports_testnet", "supports_independent_orders"]
