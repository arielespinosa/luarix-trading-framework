from django.db import models

from core.models import TimestampedModel
from backtesting.models.run import BacktestRun


class TradeDirectionChoices(models.TextChoices):
    LONG = "LONG", "Long"
    SHORT = "SHORT", "Short"


class TradeExitReasonChoices(models.TextChoices):
    TP = "TP", "Take Profit"
    SL = "SL", "Stop Loss"


class Trade(TimestampedModel):
    """Mirror de TradeRecord (app/rendering/stats.py del framework)."""

    backtest_run = models.ForeignKey(BacktestRun, on_delete=models.CASCADE, related_name="trades")
    entry_id = models.CharField(max_length=64)
    direction = models.CharField(max_length=5, choices=TradeDirectionChoices.choices)
    signal_time = models.DateTimeField()
    fill_time = models.DateTimeField(null=True, blank=True)
    fill_price = models.FloatField(null=True, blank=True)
    tp_price = models.FloatField(null=True, blank=True)
    sl_price = models.FloatField(null=True, blank=True)
    quantity = models.FloatField(null=True, blank=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    exit_price = models.FloatField(null=True, blank=True)
    exit_reason = models.CharField(max_length=2, choices=TradeExitReasonChoices.choices, null=True, blank=True)
    pnl = models.FloatField(null=True, blank=True)
    pnl_pct = models.FloatField(null=True, blank=True)
    hold_duration = models.DurationField(null=True, blank=True)
    # Qué nodo del grafo (market-order/limit-order) originó este trade, y una
    # copia del contexto (WorkflowRun.context_data) en el instante de la
    # señal — ver PaperBacktestRunner._track_entry_nodes/_on_execution_report.
    # SET_NULL (no CASCADE): borrar el nodo no debe borrar el historial ya cerrado.
    entry_node = models.ForeignKey(
        "workflows.WorkflowNode", null=True, blank=True, on_delete=models.SET_NULL, related_name="trades"
    )
    signal_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("backtest_run", "entry_id")

    def __str__(self):
        return f"Trade({self.entry_id}, {self.direction})"


class TradeEventType(models.TextChoices):
    """Mirror de los eventos que hoy escribe TradeJournal (trade_journal.py) como
    JSON anidado — aquí relacional para poder consultarlos. NOTA: ese
    trade_journal.py (raíz del repo) es del pipeline LEGACY (contexts.py/
    pipeline.py), no de PaperBacktestRunner (el runner real que genera Trade
    hoy) — las filas de este modelo se poblan desde PaperBacktestRunner
    directamente, no desde ese script legacy."""

    SIGNAL = "SIGNAL", "Signal"
    FILL = "FILL", "Fill"
    TP_HIT = "TP_HIT", "TP Hit"
    SL_HIT = "SL_HIT", "SL Hit"
    CANCEL = "CANCEL", "Cancel"
    UPDATE = "UPDATE", "Update"


class TradeEvent(models.Model):
    trade = models.ForeignKey(Trade, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=8, choices=TradeEventType.choices)
    timestamp = models.DateTimeField()
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"TradeEvent({self.event_type}@{self.timestamp})"
