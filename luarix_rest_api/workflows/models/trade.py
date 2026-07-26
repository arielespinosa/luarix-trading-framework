from django.db import models

from brokers.models.order import OrderStatusChoices
from core.choices import SideChoices
from core.models import TimestampedModel
from workflows.models.execution import WorkflowRun
from workflows.models.node import WorkflowNode


class TradeStatus(models.TextChoices):
    """PENDING: solo existe la orden de entrada. ACTIVE: la entrada llenó,
    TP+SL creados como órdenes independientes. CLOSED_TP/CLOSED_SL: una de
    las dos llenó, la otra fue cancelada. CANCELLED: la entrada nunca llegó
    a llenar. Ver el plan de "Trade: Entry+TP+SL" -- diseño explícito del
    usuario, no un TradePlan aparte."""

    PENDING = "PENDING", "Pending"
    ACTIVE = "ACTIVE", "Active"
    CLOSED_TP = "CLOSED_TP", "Closed (Take Profit)"
    CLOSED_SL = "CLOSED_SL", "Closed (Stop Loss)"
    CANCELLED = "CANCELLED", "Cancelled"


class TradeExitReasonChoices(models.TextChoices):
    TP = "TP", "Take Profit"
    SL = "SL", "Stop Loss"


class Trade(TimestampedModel):
    """Una operación independiente (no-OCO): una entrada + su TP + su SL,
    cada una como `Order` propia relacionada por FK (ver `Order.trade`/
    `Order.role` abajo) -- no strings sueltos. Camino PARALELO a OCO
    (`app/brokers/base.py::place_oco_order`), que sigue existiendo sin
    cambios; este modelo solo existe para grafos/nodos que opten
    explícitamente por `order_mode="independent"` (ver
    `workflows/execution/nodes/execution.py`).

    Enganchado a `WorkflowRun`, no a `BacktestRun` -- `PaperBacktestRunner`
    SIEMPRE crea un `WorkflowRun` real (`engine.start_run(BACKTEST)`,
    `backtesting/execution/paper_runner.py`), así que un solo modelo cubre
    modo vivo/draft (`MANUAL`/`ON_CANDLE`) y backtest (`BACKTEST`) sin
    duplicar nada -- ver el plan."""

    workflow_run = models.ForeignKey(WorkflowRun, on_delete=models.CASCADE, related_name="trades")
    strategy = models.ForeignKey("strategies.Strategy", on_delete=models.PROTECT, related_name="independent_trades")
    symbol = models.CharField(max_length=20)
    side = models.CharField(max_length=4, choices=SideChoices.choices)
    status = models.CharField(max_length=10, choices=TradeStatus.choices, default=TradeStatus.PENDING)

    # Denormalizados para lectura rápida del snapshot de Operations
    # (workflows/execution/operations_snapshot.py) sin resolver la FK de
    # Order cada vez -- Order sigue siendo la fuente autoritativa.
    quantity = models.FloatField(null=True, blank=True)
    entry_price = models.FloatField(null=True, blank=True)
    tp_price = models.FloatField(null=True, blank=True)
    sl_price = models.FloatField(null=True, blank=True)
    exit_price = models.FloatField(null=True, blank=True)
    pnl = models.FloatField(null=True, blank=True)
    pnl_pct = models.FloatField(null=True, blank=True)
    exit_reason = models.CharField(max_length=2, choices=TradeExitReasonChoices.choices, null=True, blank=True)

    signal_time = models.DateTimeField(null=True, blank=True)
    fill_time = models.DateTimeField(null=True, blank=True)
    exit_time = models.DateTimeField(null=True, blank=True)

    # Mismo patrón de trazabilidad que backtesting.Trade.entry_node --
    # SET_NULL, no CASCADE: borrar el nodo no debe borrar el historial cerrado.
    entry_node = models.ForeignKey(WorkflowNode, null=True, blank=True, on_delete=models.SET_NULL, related_name="independent_trades")

    # Vincula las 3 entradas de un mismo grupo tranche (30/40/30) -- solo
    # para query/reporting, NO reemplaza `context_data["_internal"]
    # ["_tranche_groups"]` (mecanismo real de cancelación de hermanas
    # pendientes, ya existente y sin cambios, ver TrancheEntryExecutor).
    tranche_group_key = models.CharField(max_length=64, null=True, blank=True)

    metadata = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"Trade({self.symbol}, {self.side}, {self.status})"

    @property
    def entry_order(self) -> "Order | None":
        return next((o for o in self.orders.all() if o.role == OrderRole.ENTRY), None)

    @property
    def tp_order(self) -> "Order | None":
        return next((o for o in self.orders.all() if o.role == OrderRole.TAKE_PROFIT), None)

    @property
    def sl_order(self) -> "Order | None":
        return next((o for o in self.orders.all() if o.role == OrderRole.STOP_LOSS), None)


class OrderRole(models.TextChoices):
    ENTRY = "entry", "Entry"
    TAKE_PROFIT = "take_profit", "Take Profit"
    STOP_LOSS = "stop_loss", "Stop Loss"


class Order(TimestampedModel):
    """Orden real colocada por el motor para un `Trade` en modo
    independiente -- mismo shape de campos que `brokers.models.Order`
    (mismos `SideChoices`/`OrderStatusChoices` ya compartidos), pero
    enganchada a `Trade`, no a una `BrokerAccount` real: `brokers.Order.
    broker_account` es obligatorio (PROTECT, sin null=True) porque su único
    uso real hoy es replicar órdenes de copytrading con cuenta real -- no
    encaja para backtest/draft-testing/paperbroker, que no tienen cuenta
    real en absoluto (el motor coloca estas órdenes contra PaperBroker
    simulado incluso cuando el grafo tiene un broker de datos real
    conectado). Ver el plan de "Trade: Entry+TP+SL" para el razonamiento
    completo de por qué no se reusa `brokers.models.Order` tal cual."""

    trade = models.ForeignKey(Trade, on_delete=models.CASCADE, related_name="orders")
    role = models.CharField(max_length=16, choices=OrderRole.choices)
    symbol = models.CharField(max_length=20)
    side = models.CharField(max_length=4, choices=SideChoices.choices)
    order_type = models.CharField(max_length=20)  # "MARKET"/"LIMIT"/"STOP_LOSS_LIMIT" -- mismos valores que app.core.models.orders.OrderType
    quantity = models.FloatField()
    price = models.FloatField(null=True, blank=True)
    stop_price = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=OrderStatusChoices.choices, default=OrderStatusChoices.NEW)
    client_order_id = models.CharField(max_length=64, unique=True)
    exchange_order_id = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    fill_price = models.FloatField(null=True, blank=True)
    filled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # A lo sumo una orden de cada rol por Trade -- refuerza a nivel
            # de BD la invariante "un Trade = una entrada + un TP + un SL" de
            # esta V1 (múltiples TP es una extensión futura, no de este alcance).
            models.UniqueConstraint(fields=["trade", "role"], name="one_order_per_role_per_trade"),
        ]

    def __str__(self):
        return f"Order({self.role}, {self.symbol}, {self.side}, {self.status})"


class TradeEventType(models.TextChoices):
    """Mismo shape que backtesting.models.trade.TradeEventType -- espejo
    directo, mismo nivel de trazabilidad que ya tiene OCO en backtest."""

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
