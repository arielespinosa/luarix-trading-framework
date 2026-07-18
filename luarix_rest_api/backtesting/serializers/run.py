from rest_framework import serializers

from backtesting.models import BacktestRun


class BacktestRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = BacktestRun
        fields = [
            "id", "strategy", "workflow_run", "data_source_account", "symbol", "timeframe",
            "initial_capital", "final_capital", "start_time", "end_time", "status",
            "processing_time_seconds", "config_snapshot", "equity_curve", "logs",
            "total_pnl", "total_pnl_pct", "trade_pnl", "total_fees", "n_trades", "n_tp", "n_sl",
            "win_rate", "long_trades", "short_trades", "long_win_rate", "short_win_rate",
            "avg_win", "avg_loss", "largest_win", "largest_loss", "profit_factor", "expectancy",
            "avg_trade", "max_consecutive_wins", "max_consecutive_losses", "best_run", "worst_run",
            "longest_trade_duration", "trades_per_day", "avg_monthly_return", "apr",
            "max_drawdown", "max_drawdown_pct", "created_at", "updated_at",
        ]
        read_only_fields = [
            field for field in fields
            if field not in ("strategy", "data_source_account", "symbol", "timeframe", "initial_capital", "start_time")
        ]


class BacktestRunCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BacktestRun
        fields = ["strategy", "data_source_account", "symbol", "timeframe", "initial_capital", "start_time"]
