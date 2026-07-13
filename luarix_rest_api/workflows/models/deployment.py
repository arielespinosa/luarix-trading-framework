from django.conf import settings
from django.db import models

from core.models import TimestampedModel


class WorkflowDeploymentAction(models.TextChoices):
    DEPLOY = "deploy", "Deploy"
    PAUSE = "pause", "Pause"
    RESUME = "resume", "Resume"
    STOP = "stop", "Stop"


class WorkflowDeployment(TimestampedModel):
    """Auditoría de cada llamada a deploy/pause/resume/stop (ver
    workflows/execution/lifecycle.py) — incluye intentos fallidos de
    deploy/resume (validation_errors poblado, resulting_run/snapshot en
    None), no solo los exitosos."""

    graph = models.ForeignKey("workflows.WorkflowGraph", on_delete=models.CASCADE, related_name="deployments")
    action = models.CharField(max_length=10, choices=WorkflowDeploymentAction.choices)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    validation_errors = models.JSONField(default=list, blank=True)
    resulting_run = models.ForeignKey(
        "workflows.WorkflowRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    snapshot = models.ForeignKey(
        "workflows.WorkflowGraphSnapshot", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"WorkflowDeployment({self.graph_id}, {self.action})"
