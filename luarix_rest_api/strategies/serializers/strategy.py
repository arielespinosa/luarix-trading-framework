from rest_framework import serializers

from strategies.models import Strategy


class StrategySerializer(serializers.ModelSerializer):
    class Meta:
        model = Strategy
        fields = ["id", "name", "symbol", "capital", "start", "side", "fractal", "status", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]
