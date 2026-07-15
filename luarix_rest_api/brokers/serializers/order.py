from rest_framework import serializers

from brokers.models import Order


class OrderSerializer(serializers.ModelSerializer):
    class Meta:
        model = Order
        # `raw_response` omitted deliberately -- internal debugging payload,
        # not meant for the UI.
        fields = [
            "id", "broker_account", "strategy", "symbol", "side", "order_type",
            "quantity", "price", "time_in_force", "status", "client_order_id",
            "exchange_order_id", "oco_list_id", "metadata", "created_at", "updated_at",
        ]
        read_only_fields = fields
