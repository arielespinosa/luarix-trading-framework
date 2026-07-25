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
    # CharField crudo, no PrimaryKeyRelatedField -- ese hacía un
    # `.get(pk=...)` A LA BASE DE DATOS POR NODO durante `is_valid()`
    # (confirmado con cProfile: 69 queries/8.5s para un grafo de 69 nodos,
    # más caro que TODO el resto del ciclo sync+execute ya optimizado
    # junto -- ver el plan de perf). `WorkflowGraphSyncSerializer.validate()`
    # abajo resuelve todos los `type` de una sola query (bulk) y reemplaza
    # el string por la instancia real de `NodeDefinition`, mismo shape que
    # `.save()` ya esperaba de `PrimaryKeyRelatedField`.
    type = serializers.CharField()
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


_NODE_UPDATE_FIELDS = ["type", "label", "position", "config", "input_overrides", "disabled", "on_error", "comment"]
_EDGE_UPDATE_FIELDS = ["source_node", "source_port", "target_node", "target_port"]


class WorkflowGraphSyncSerializer(serializers.Serializer):
    """Recibe el `StrategyGraph` tal cual lo manda el frontend
    (lib/ai-copilot/graphAdapter.ts) y sincroniza los WorkflowNode/
    WorkflowEdge del grafo por DIFF (comparando por `client_id`), no por
    reemplazo total -- ver el plan de perf: borrar y recrear TODO en cada
    sync (a) costaba `2×N` INSERTs individuales sin motivo (la mayoría de
    los nodos no cambia entre un sync y el siguiente) y (b) `WorkflowEdge`/
    `NodeExecutionLog` son FK a `WorkflowNode` con `on_delete=CASCADE`, así
    que recrear un nodo sin cambios igual le volaba su historial de
    ejecución. Acá los nodos/aristas SIN cambios conservan su PK real."""

    name = serializers.CharField()
    version = serializers.IntegerField(default=1)
    nodes = GraphNodeSerializer(many=True)
    edges = GraphEdgeSerializer(many=True)

    def validate(self, attrs):
        # Resuelve TODOS los `node["type"]` (strings, ver GraphNodeSerializer)
        # contra NodeDefinition en UNA query -- reemplaza cada string por la
        # instancia real, in-place, para que `.save()` siga recibiendo
        # exactamente lo que esperaba de PrimaryKeyRelatedField.
        type_ids = {n["type"] for n in attrs["nodes"]}
        types_by_pk = NodeDefinition.objects.in_bulk(type_ids)
        missing = type_ids - set(types_by_pk)
        if missing:
            raise serializers.ValidationError(
                {"nodes": [f"Unknown node type(s): {', '.join(sorted(missing))}."]}
            )
        for node in attrs["nodes"]:
            node["type"] = types_by_pk[node["type"]]
        return attrs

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

        # --- Nodos: diff por client_id, no delete+recreate -----------------
        existing_nodes = {n.client_id: n for n in graph.nodes.all()}
        incoming_node_ids = {n["id"] for n in data["nodes"]}

        stale_node_ids = set(existing_nodes) - incoming_node_ids
        if stale_node_ids:
            # Genuinamente eliminados por el usuario -- cascada se lleva
            # sus WorkflowEdge/NodeExecutionLog también, correctamente (ya
            # no hay nodo al que referenciar).
            graph.nodes.filter(client_id__in=stale_node_ids).delete()

        nodes_to_create: list[WorkflowNode] = []
        nodes_to_update: list[WorkflowNode] = []
        for node_data in data["nodes"]:
            cid = node_data["id"]
            existing_node = existing_nodes.get(cid)
            if existing_node is None:
                nodes_to_create.append(WorkflowNode(
                    graph=graph,
                    client_id=cid,
                    type=node_data["type"],
                    label=node_data.get("label", ""),
                    position=node_data.get("position", {}),
                    config=node_data.get("config", {}),
                    input_overrides=node_data.get("inputOverrides"),
                    disabled=node_data.get("disabled", False),
                    on_error=node_data.get("onError", "stop"),
                    comment=node_data.get("comment") or None,
                ))
            else:
                # Mismo PK -- preserva `WorkflowEdge`/`NodeExecutionLog`
                # existentes de este nodo si su contenido no cambió (y los
                # actualiza in-place si sí cambió, sin recrear la fila).
                existing_node.type = node_data["type"]
                existing_node.label = node_data.get("label", "")
                existing_node.position = node_data.get("position", {})
                existing_node.config = node_data.get("config", {})
                existing_node.input_overrides = node_data.get("inputOverrides")
                existing_node.disabled = node_data.get("disabled", False)
                existing_node.on_error = node_data.get("onError", "stop")
                existing_node.comment = node_data.get("comment") or None
                nodes_to_update.append(existing_node)

        if nodes_to_create:
            nodes_to_create = WorkflowNode.objects.bulk_create(nodes_to_create)
        if nodes_to_update:
            WorkflowNode.objects.bulk_update(nodes_to_update, _NODE_UPDATE_FIELDS)

        nodes_by_client_id = {n.client_id: n for n in (*nodes_to_create, *nodes_to_update)}

        # --- Aristas: mismo patrón de diff ----------------------------------
        existing_edges = {e.client_id: e for e in graph.edges.all()}
        incoming_edge_ids = {e["id"] for e in data["edges"]}

        stale_edge_ids = set(existing_edges) - incoming_edge_ids
        if stale_edge_ids:
            graph.edges.filter(client_id__in=stale_edge_ids).delete()

        edges_to_create: list[WorkflowEdge] = []
        edges_to_update: list[WorkflowEdge] = []
        for edge_data in data["edges"]:
            cid = edge_data["id"]
            source = edge_data["source"]
            target = edge_data["target"]
            source_node = nodes_by_client_id[source["nodeId"]]
            target_node = nodes_by_client_id[target["nodeId"]]
            existing_edge = existing_edges.get(cid)
            if existing_edge is None:
                edges_to_create.append(WorkflowEdge(
                    graph=graph,
                    client_id=cid,
                    source_node=source_node,
                    source_port=source.get("output", "out"),
                    target_node=target_node,
                    target_port=target.get("input", "in"),
                ))
            else:
                existing_edge.source_node = source_node
                existing_edge.source_port = source.get("output", "out")
                existing_edge.target_node = target_node
                existing_edge.target_port = target.get("input", "in")
                edges_to_update.append(existing_edge)

        if edges_to_create:
            WorkflowEdge.objects.bulk_create(edges_to_create)
        if edges_to_update:
            WorkflowEdge.objects.bulk_update(edges_to_update, _EDGE_UPDATE_FIELDS)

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
