from rest_framework import serializers

from strategies.models import Strategy


class StrategySerializer(serializers.ModelSerializer):
    class Meta:
        model = Strategy
        fields = ["id", "name", "symbol", "capital", "start", "side", "status", "active_run_id", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]
