from django.db import models

from core.choices import TimeframeChoices
from core.models import OwnedModel, TimestampedModel


class BacktestRunStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    RUNNING = "running", "Running"
    PAUSED = "paused", "Paused"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"


class BacktestRun(OwnedModel, TimestampedModel):
    """Mirror de BacktestStats (app/rendering/stats.py del framework) — las métricas
    resumen se rellenan al llamar BacktestStats.finish(), por eso son
    null/blank hasta status=COMPLETED."""

    strategy = models.ForeignKey("strategies.Strategy", on_delete=models.PROTECT, related_name="backtest_runs")
    workflow_run = models.ForeignKey(
        "workflows.WorkflowRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="backtest_runs"
    )
    data_source_account = models.ForeignKey(
        "brokers.BrokerAccount", on_delete=models.PROTECT, related_name="backtest_runs"
    )
    symbol = models.ForeignKey(
        "core.Instrument", on_delete=models.PROTECT, related_name="backtest_runs", db_column="symbol"
    )
    timeframe = models.CharField(max_length=4, choices=TimeframeChoices.choices)
    initial_capital = models.FloatField()
    final_capital = models.FloatField(null=True, blank=True)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=BacktestRunStatus.choices, default=BacktestRunStatus.PENDING)
    # Avance 0-100 mientras `status=RUNNING`. Existe porque el progreso solo
    # viajaba por WebSocket (`PaperBacktestRunner._send_progress`) y no se
    # guardaba en ningún sitio: al salir de la vista Live no había forma de
    # volver a saber cómo iba la corrida, y la tabla History enseñaba una
    # corrida "Running" con todo en cero durante minutos -- indistinguible de
    # una colgada.
    progress_pct = models.FloatField(null=True, blank=True)
    processing_time_seconds = models.FloatField(null=True, blank=True)
    config_snapshot = models.JSONField(default=dict, blank=True)
    equity_curve = models.JSONField(default=list, blank=True)  # lista de [timestamp, capital]
    logs = models.JSONField(default=list, blank=True)  # narrativa curada de la corrida, ver paper_runner.py

    # --- Métricas resumen, mirror 1:1 de BacktestStats.to_dict() ---
    total_pnl = models.FloatField(null=True, blank=True)
    total_pnl_pct = models.FloatField(null=True, blank=True)
    trade_pnl = models.FloatField(null=True, blank=True)
    total_fees = models.FloatField(null=True, blank=True)
    n_trades = models.IntegerField(null=True, blank=True)
    n_tp = models.IntegerField(null=True, blank=True)
    n_sl = models.IntegerField(null=True, blank=True)
    win_rate = models.FloatField(null=True, blank=True)
    long_trades = models.IntegerField(null=True, blank=True)
    short_trades = models.IntegerField(null=True, blank=True)
    long_win_rate = models.FloatField(null=True, blank=True)
    short_win_rate = models.FloatField(null=True, blank=True)
    avg_win = models.FloatField(null=True, blank=True)
    avg_loss = models.FloatField(null=True, blank=True)
    largest_win = models.FloatField(null=True, blank=True)
    largest_loss = models.FloatField(null=True, blank=True)
    profit_factor = models.FloatField(null=True, blank=True)
    expectancy = models.FloatField(null=True, blank=True)
    avg_trade = models.FloatField(null=True, blank=True)
    max_consecutive_wins = models.IntegerField(null=True, blank=True)
    max_consecutive_losses = models.IntegerField(null=True, blank=True)
    best_run = models.FloatField(null=True, blank=True)
    worst_run = models.FloatField(null=True, blank=True)
    longest_trade_duration = models.DurationField(null=True, blank=True)
    trades_per_day = models.FloatField(null=True, blank=True)
    avg_monthly_return = models.FloatField(null=True, blank=True)
    apr = models.FloatField(null=True, blank=True)
    max_drawdown = models.FloatField(null=True, blank=True)
    max_drawdown_pct = models.FloatField(null=True, blank=True)

    def __str__(self):
        return f"BacktestRun({self.symbol}, {self.start_time:%Y-%m-%d})"
