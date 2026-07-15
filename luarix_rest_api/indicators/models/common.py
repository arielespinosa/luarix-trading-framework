from django.db import models

from core.choices import TimeframeChoices
from core.models import OwnedModel, TimestampedModel


class IndicatorGroup(models.TextChoices):
    CLASSIC = "classic", "Classic"
    SMC = "smc", "SMC"
    ANALYSIS = "analysis", "Analysis"


class DetectionRunStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    RUNNING = "running", "Running"
    SUCCESS = "success", "Success"
    FAILED = "failed", "Failed"


class DetectionRun(OwnedModel, TimestampedModel):
    """
    Une "una futura ruta dispara el cálculo real" con "los resultados quedan
    persistidos como filas de elemento": cada corrida del motor (pandas_luarix)
    crea un DetectionRun, y cada elemento que produce marca
    source=DETECTED + detection_run=<esta corrida>, quedando trazable qué
    parámetros exactos (config_snapshot) generaron cada fila.
    """

    symbol = models.CharField(max_length=20, db_index=True)
    timeframe = models.CharField(max_length=4, choices=TimeframeChoices.choices, db_index=True)
    group = models.CharField(max_length=10, choices=IndicatorGroup.choices)
    indicator_key = models.CharField(max_length=64)
    config_snapshot = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=DetectionRunStatus.choices, default=DetectionRunStatus.SUCCESS)
    error_message = models.TextField(blank=True)
    # Un solo DetectionRun reusado por (workflow_run, source_node) durante
    # toda la vida de un despliegue en vivo (mismo ciclo de vida que
    # WorkflowGraph.active_run) — null=True en ambos para no romper el caso
    # de uso original (cálculo puntual sin pasar por workflows). Ver
    # workflows/execution/indicator_persistence.py.
    workflow_run = models.ForeignKey(
        "workflows.WorkflowRun", null=True, blank=True, on_delete=models.CASCADE, related_name="detection_runs"
    )
    source_node = models.ForeignKey(
        "workflows.WorkflowNode", null=True, blank=True, on_delete=models.CASCADE, related_name="detection_runs"
    )

    class Meta:
        unique_together = [("workflow_run", "source_node")]

    def __str__(self):
        return f"{self.indicator_key}:{self.symbol}:{self.timeframe}@{self.started_at:%Y-%m-%d %H:%M}"
