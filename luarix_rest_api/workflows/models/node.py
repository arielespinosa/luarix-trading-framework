from django.db import models

from core.models import TimestampedModel
from workflows.models.graph import WorkflowGraph


class WorkflowNode(TimestampedModel):
    """Mirror de GraphNode (lib/ai-copilot/graphAdapter.ts). `type` es FK al
    catálogo real (workflows.NodeDefinition, ya poblado vía fixtures) —
    integridad referencial y permite buscar el NodeExecutor por node.type_id
    (ver workflows/execution/registry.py)."""

    graph = models.ForeignKey(WorkflowGraph, on_delete=models.CASCADE, related_name="nodes")
    client_id = models.CharField(max_length=64)  # GraphNode.id tal cual lo manda el frontend
    type = models.ForeignKey("workflows.NodeDefinition", on_delete=models.PROTECT, related_name="workflow_nodes")
    label = models.CharField(max_length=128, blank=True, null=True, default=None)  # None/"" = sin
    # override manual -- el label a mostrar se calcula al vuelo desde NodeDefinition.label_template + config
    # (ver workflows/models/graph_serialization.py::nodes_to_json); un valor no-vacío es un rename explícito.
    position = models.JSONField(default=dict)  # {x, y}

    # El frontend guarda todo mezclado en un solo GraphNode.config plano; acá se
    # separa por conveniencia de modelado (config = cálculo/comportamiento,
    # draw_config = solo estilo visual vía drawStyleParams: color/lineWidth/lineStyle).
    # El split/merge contra el contrato plano del frontend es trabajo de la capa
    # de serializer (fuera de este plan).
    config = models.JSONField(default=dict, blank=True)
    draw_config = models.JSONField(default=dict, blank=True)
    input_overrides = models.JSONField(null=True, blank=True)  # mirror de GraphNode.inputOverrides

    class Meta:
        unique_together = ("graph", "client_id")

    def __str__(self):
        return f"{self.type_id}:{self.client_id}"
