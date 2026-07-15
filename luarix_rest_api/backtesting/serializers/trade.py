from rest_framework import serializers

from backtesting.models import Trade, TradeEvent


class TradeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Trade
        fields = [
            "id", "backtest_run", "entry_id", "direction", "signal_time", "fill_time", "fill_price",
            "tp_price", "sl_price", "quantity", "exit_time", "exit_price", "exit_reason",
            "pnl", "pnl_pct", "hold_duration", "entry_node", "signal_snapshot",
            "created_at", "updated_at",
        ]


class TradeEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = TradeEvent
        fields = ["id", "trade", "event_type", "timestamp", "payload", "created_at"]
