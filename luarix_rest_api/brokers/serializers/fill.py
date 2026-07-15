from rest_framework import serializers

from brokers.models import Fill


class FillSerializer(serializers.ModelSerializer):
    class Meta:
        model = Fill
        fields = [
            "id", "order", "symbol", "side", "quantity", "price", "fee",
            "fee_asset", "fill_id", "timestamp", "created_at", "updated_at",
        ]
        read_only_fields = fields
