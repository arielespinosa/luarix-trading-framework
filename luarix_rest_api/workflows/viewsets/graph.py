from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from workflows.execution.log_utils import append_validation_logs
from workflows.execution.validation import validate_graph_health
from workflows.models import WorkflowGraphSnapshotReason
from workflows.serializers import WorkflowGraphReadSerializer, WorkflowGraphSyncSerializer
from workflows.viewsets.mixins import StrategyScopedMixin


class WorkflowGraphView(StrategyScopedMixin, APIView):
    """Sync de punta a punta del grafo completo de una Strategy — reemplazo
    total (no CRUD granular por nodo/edge), coincide con cómo el frontend
    trata el grafo como un solo blob (StrategyGraph, graphAdapter.ts)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"name": strategy.name, "version": 1, "nodes": [], "edges": []})
        return Response(WorkflowGraphReadSerializer(graph).data)

    def put(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        serializer = WorkflowGraphSyncSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # `?autosave=1` distingue un guardado automático (debounced, mucho
        # más frecuente) de uno manual/antes de correr o desplegar -- solo
        # afecta qué tan agresivo es el podado de WorkflowGraphSnapshot
        # (ver WorkflowGraphSnapshotManager), no la validación ni el sync en
        # sí, que son idénticos en ambos casos.
        is_autosave = request.query_params.get("autosave") == "1"
        snapshot_reason = WorkflowGraphSnapshotReason.AUTOSAVE if is_autosave else WorkflowGraphSnapshotReason.MANUAL_SAVE
        graph = serializer.save(strategy=strategy, performed_by=request.user, snapshot_reason=snapshot_reason)

        # La respuesta HTTP siempre lleva el estado de validación COMPLETO de
        # este guardado, ya en shape {id, time, level, message} con id
        # ESTABLE por contenido -- el mismo problema sin resolver produce el
        # mismo id en cada guardado/autosave, así que el cliente puede
        # empujarlo tal cual a `applyServerLog` sin duplicar entradas
        # visualmente aunque ya estuviera logueado antes. Lo que se persiste
        # en Strategy.logs sí se deduplica por ese id (append_validation_logs),
        # para no apilar el mismo aviso sin resolver en cada autosave.
        validation = append_validation_logs(strategy, validate_graph_health(graph))

        return Response({**WorkflowGraphReadSerializer(graph).data, "validation": validation})
