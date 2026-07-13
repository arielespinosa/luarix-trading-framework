from django.conf import settings
from django.db import models

from core.models import TimestampedModel
from workflows.models.graph import WorkflowGraphStatus
from workflows.models.graph_serialization import edges_to_json, nodes_to_json


class WorkflowGraphSnapshotReason(models.TextChoices):
    MANUAL_SAVE = "manual_save", "Manual Save"
    DEPLOY = "deploy", "Deploy"


class WorkflowGraphSnapshotManager(models.Manager):
    def create_from_graph(self, graph, *, reason, created_by=None):
        return self.create(
            graph=graph,
            version=graph.version,
            status_at_snapshot=graph.status,
            reason=reason,
            nodes_json=nodes_to_json(graph),
            edges_json=edges_to_json(graph),
            created_by=created_by,
        )


class WorkflowGraphSnapshot(TimestampedModel):
    """Foto de nodes/edges tomada ANTES de reemplazarlos — antes de un PUT
    destructivo sobre un grafo ya existente (reason=MANUAL_SAVE) o antes de
    un deploy/resume exitoso (reason=DEPLOY). Da rollback/auditoría sin un
    motor de diff real."""

    graph = models.ForeignKey("workflows.WorkflowGraph", on_delete=models.CASCADE, related_name="snapshots")
    version = models.IntegerField()
    status_at_snapshot = models.CharField(max_length=10, choices=WorkflowGraphStatus.choices)
    reason = models.CharField(max_length=20, choices=WorkflowGraphSnapshotReason.choices)
    nodes_json = models.JSONField(default=list)
    edges_json = models.JSONField(default=list)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    objects = WorkflowGraphSnapshotManager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Snapshot({self.graph_id}, v{self.version}, {self.reason})"
