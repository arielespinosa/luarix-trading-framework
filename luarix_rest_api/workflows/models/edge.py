from django.db import models

from core.models import TimestampedModel
from workflows.models.graph import WorkflowGraph
from workflows.models.node import WorkflowNode


class WorkflowEdge(TimestampedModel):
    """Mirror de GraphEdge. Referencia los nodos por FK real (no por client_id
    de texto) ya que source/target siempre apuntan a un WorkflowNode de la
    MISMA graph."""

    graph = models.ForeignKey(WorkflowGraph, on_delete=models.CASCADE, related_name="edges")
    client_id = models.CharField(max_length=64)
    source_node = models.ForeignKey(WorkflowNode, on_delete=models.CASCADE, related_name="outgoing_edges")
    source_port = models.CharField(max_length=32, default="out")
    target_node = models.ForeignKey(WorkflowNode, on_delete=models.CASCADE, related_name="incoming_edges")
    target_port = models.CharField(max_length=32, default="in")

    class Meta:
        unique_together = ("graph", "client_id")

    def __str__(self):
        return f"{self.source_node_id}:{self.source_port} -> {self.target_node_id}:{self.target_port}"
