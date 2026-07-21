from django.db import transaction
from rest_framework import serializers

from workflows.models import (
    NodeDefinition,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowGraphSnapshot,
    WorkflowGraphSnapshotReason,
    WorkflowNode,
)
from workflows.models.graph_serialization import edges_to_json, nodes_to_json


class GraphNodeSerializer(serializers.Serializer):
    id = serializers.CharField()
    type = serializers.PrimaryKeyRelatedField(queryset=NodeDefinition.objects.all())
    label = serializers.CharField(required=False, allow_blank=True, default="")
    position = serializers.JSONField(default=dict)
    config = serializers.JSONField(default=dict)
    inputOverrides = serializers.JSONField(required=False, allow_null=True, default=None)
    disabled = serializers.BooleanField(required=False, default=False)
    onError = serializers.ChoiceField(choices=["stop", "continue"], required=False, default="stop")
    comment = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None)


class GraphEdgeSerializer(serializers.Serializer):
    id = serializers.CharField()
    source = serializers.DictField()
    target = serializers.DictField()


class WorkflowGraphSyncSerializer(serializers.Serializer):
    """Recibe el `StrategyGraph` tal cual lo manda el frontend
    (lib/ai-copilot/graphAdapter.ts) y hace un reemplazo TOTAL de los
    WorkflowNode/WorkflowEdge del grafo — no hay diffing incremental,
    coincide con cómo el frontend ya trata el grafo como un blob único."""

    name = serializers.CharField()
    version = serializers.IntegerField(default=1)
    nodes = GraphNodeSerializer(many=True)
    edges = GraphEdgeSerializer(many=True)

    @transaction.atomic
    def save(self, strategy, performed_by=None, snapshot_reason=WorkflowGraphSnapshotReason.MANUAL_SAVE):
        data = self.validated_data

        # Snapshot del grafo tal como estaba ANTES de pisarlo — solo si ya
        # existía (el primer PUT que lo crea no tiene nada previo que
        # preservar). Se toma ANTES de update_or_create(): si se tomara
        # después, ya reflejaría name/version NUEVOS del payload, no los
        # viejos que se están reemplazando. `snapshot_reason` distingue un
        # autosave (podado agresivamente, ver WorkflowGraphSnapshotManager)
        # de un guardado manual/deploy real (nunca podado).
        existing = WorkflowGraph.objects.filter(strategy=strategy).first()
        if existing is not None:
            WorkflowGraphSnapshot.objects.create_from_graph(
                existing, reason=snapshot_reason, created_by=performed_by
            )

        graph, _ = WorkflowGraph.objects.update_or_create(
            strategy=strategy, defaults={"name": data["name"], "version": data["version"]},
        )
        graph.nodes.all().delete()  # cascada: también borra WorkflowEdge/NodeExecutionLog de este grafo

        nodes_by_client_id = {}
        for node_data in data["nodes"]:
            node = WorkflowNode.objects.create(
                graph=graph,
                client_id=node_data["id"],
                type=node_data["type"],
                label=node_data.get("label", ""),
                position=node_data.get("position", {}),
                config=node_data.get("config", {}),
                input_overrides=node_data.get("inputOverrides"),
                disabled=node_data.get("disabled", False),
                on_error=node_data.get("onError", "stop"),
                comment=node_data.get("comment") or None,
            )
            nodes_by_client_id[node_data["id"]] = node

        for edge_data in data["edges"]:
            source = edge_data["source"]
            target = edge_data["target"]
            WorkflowEdge.objects.create(
                graph=graph,
                client_id=edge_data["id"],
                source_node=nodes_by_client_id[source["nodeId"]],
                source_port=source.get("output", "out"),
                target_node=nodes_by_client_id[target["nodeId"]],
                target_port=target.get("input", "in"),
            )
        return graph


class WorkflowGraphReadSerializer(serializers.ModelSerializer):
    """Devuelve el grafo en el mismo shape `StrategyGraph` que lee el frontend."""

    nodes = serializers.SerializerMethodField()
    edges = serializers.SerializerMethodField()

    class Meta:
        model = WorkflowGraph
        fields = ["name", "version", "nodes", "edges"]

    def get_nodes(self, graph):
        return nodes_to_json(graph)

    def get_edges(self, graph):
        return edges_to_json(graph)
