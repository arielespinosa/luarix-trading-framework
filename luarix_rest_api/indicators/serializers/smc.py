from rest_framework import serializers

from indicators.models import EqualLevel, FairValueGap, LiquiditySweep, OrderBlock, StructureEvent, Swing


class SwingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Swing
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "level", "previous_level", "crossed", "bar_index", "timestamp", "swing_type", "is_high",
            "created_at", "updated_at",
        ]


class StructureEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = StructureEvent
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "structure", "direction", "pivot", "broken_index", "broken_price", "internal", "broken_time",
            "created_at", "updated_at",
        ]


class OrderBlockSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderBlock
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "top", "bottom", "timestamp", "bar_index", "direction", "mitigated",
            "created_at", "updated_at",
        ]


class LiquiditySweepSerializer(serializers.ModelSerializer):
    class Meta:
        model = LiquiditySweep
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "swept_level", "swept_level_type", "direction", "bar_index", "timestamp",
            "created_at", "updated_at",
        ]


class FairValueGapSerializer(serializers.ModelSerializer):
    class Meta:
        model = FairValueGap
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "top", "bottom", "direction", "left_index", "right_index", "filled", "left_time",
            "created_at", "updated_at",
        ]


class EqualLevelSerializer(serializers.ModelSerializer):
    class Meta:
        model = EqualLevel
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "first_index", "second_index", "price", "bullish", "first_time", "second_time", "mitigated",
            "created_at", "updated_at",
        ]
