from django.db import models

from core.models import TimestampedModel
from workflows.models.graph import WorkflowGraph
from workflows.models.node import WorkflowNode


class WorkflowRunStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    RUNNING = "running", "Running"
    SUCCESS = "success", "Success"
    FAILED = "failed", "Failed"


class WorkflowRunMode(models.TextChoices):
    MANUAL = "manual", "Manual"
    ON_CANDLE = "on_candle", "On Candle"
    BACKTEST = "backtest", "Backtest"


class WorkflowRun(TimestampedModel):
    """Una corrida de un WorkflowGraph — puede recibir MUCHAS pasadas de
    `WorkflowEngine.execute()` a lo largo de su vida (una por vela, mientras
    el grafo está desplegado, o una por vela de un backtest completo — ver
    runner.py), cada una disparada por un trigger_node puntual (Manual
    Trigger / On Candle / ...) que solo ejecuta su sub-red alcanzable
    (workflows/execution/engine.py). No hay un único "trigger_node" a nivel
    de WorkflowRun: distintas pasadas de la misma corrida pueden venir de
    distintos nodos trigger — para saber cuál disparó una pasada puntual, se
    mira NodeExecutionLog. `context_data` es el contexto compartido
    (blackboard) que los nodos detectores van llenando vía conexión explícita
    a un nodo Context, y que otros nodos (ej. de decisión) leen — se acumula
    entre pasadas, no se resetea."""

    graph = models.ForeignKey(WorkflowGraph, on_delete=models.CASCADE, related_name="runs")
    run_mode = models.CharField(max_length=10, choices=WorkflowRunMode.choices)
    status = models.CharField(max_length=10, choices=WorkflowRunStatus.choices, default=WorkflowRunStatus.PENDING)
    context_data = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    # Snapshot del estado operativo del PaperBroker de esta corrida (ver
    # workflows/execution/operations_snapshot.py) — mismo patrón que
    # Strategy.logs: un JSONField que se sincroniza en cada dispatch_candle,
    # para que la pestaña "Operations" del builder pueda hidratarse por REST
    # al cargar/recargar, además de recibir novedades en vivo por WS.
    # pending_orders/open_positions se SOBREESCRIBEN completos en cada pasada
    # (reflejan el estado actual del PaperBroker); closed_trades se acumula.
    pending_orders = models.JSONField(default=list, blank=True)
    open_positions = models.JSONField(default=list, blank=True)
    closed_trades = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f"WorkflowRun({self.graph_id}, {self.run_mode}, {self.status})"


class NodeExecutionLogStatus(models.TextChoices):
    SUCCESS = "success", "Success"
    FAILED = "failed", "Failed"
    SKIPPED = "skipped", "Skipped"  # sin NodeExecutor registrado para ese type todavía


class NodeExecutionLog(TimestampedModel):
    """Qué produjo cada nodo en una corrida — inspector estilo n8n."""

    run = models.ForeignKey(WorkflowRun, on_delete=models.CASCADE, related_name="node_logs")
    node = models.ForeignKey(WorkflowNode, on_delete=models.CASCADE, related_name="execution_logs")
    status = models.CharField(max_length=10, choices=NodeExecutionLogStatus.choices)
    output = models.JSONField(null=True, blank=True)  # un nodo puede legítimamente devolver None (ej. get-variable sin setear)
    error_message = models.TextField(blank=True)
    executed_at = models.DateTimeField(auto_now_add=True)
    tick_time = models.DateTimeField(null=True, blank=True)  # open_time de la vela que produjo esta ejecución (None en manual/live sin vela)

    class Meta:
        ordering = ["executed_at"]

    def __str__(self):
        return f"NodeExecutionLog({self.node_id}, {self.status})"
