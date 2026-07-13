from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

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
        graph = serializer.save(strategy=strategy, performed_by=request.user)
        return Response(WorkflowGraphReadSerializer(graph).data)
