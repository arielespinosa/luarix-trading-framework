from rest_framework import serializers

from brokers.models import Position


class PositionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Position
        fields = [
            "id", "broker_account", "strategy", "entry_order", "symbol", "side",
            "quantity", "entry_price", "entry_time", "oco_id", "closed",
            "exit_price", "exit_time", "pnl", "created_at", "updated_at",
        ]
        read_only_fields = fields
