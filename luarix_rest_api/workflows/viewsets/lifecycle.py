from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from workflows.execution import lifecycle
from workflows.models import WorkflowDeploymentAction
from workflows.serializers import WorkflowGraphReadSerializer
from workflows.viewsets.mixins import StrategyScopedMixin


class WorkflowGraphLifecycleActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=WorkflowDeploymentAction.choices)
    # Solo se usa (y se requiere) en `action="deploy"` — cuenta REAL elegida
    # en el modal de lanzamiento para abastecer de velas en vivo (ver
    # marketdata.services.get_live_feed_for). Ignorado en pause/resume/stop.
    data_broker_account_id = serializers.IntegerField(required=False, allow_null=True)


class WorkflowGraphLifecycleView(StrategyScopedMixin, APIView):
    """Único punto de entrada para desplegar/pausar/reanudar/parar el grafo
    de una Strategy — hasta ahora `workflows/execution/lifecycle.py` no
    tenía ningún endpoint que lo expusiera."""

    permission_classes = [IsAuthenticated]

    _ACTIONS = {
        WorkflowDeploymentAction.DEPLOY: lifecycle.deploy,
        WorkflowDeploymentAction.PAUSE: lifecycle.pause,
        WorkflowDeploymentAction.RESUME: lifecycle.resume,
        WorkflowDeploymentAction.STOP: lifecycle.stop,
    }

    def post(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response(
                {"errors": ["La estrategia todavía no tiene un grafo guardado."]},
                status=status.HTTP_404_NOT_FOUND,
            )

        action_serializer = WorkflowGraphLifecycleActionSerializer(data=request.data)
        action_serializer.is_valid(raise_exception=True)
        action = action_serializer.validated_data["action"]

        if action == WorkflowDeploymentAction.DEPLOY:
            data_broker_account_id = action_serializer.validated_data.get("data_broker_account_id")
            if data_broker_account_id is not None:
                graph.data_broker_account_id = data_broker_account_id
                graph.save(update_fields=["data_broker_account"])

        result = self._ACTIONS[action](graph, performed_by=request.user)
        if result:  # solo deploy/resume devuelven algo, y solo si falló la validación
            return Response({"errors": result}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        graph.refresh_from_db()
        return Response({
            "status": graph.status,
            "active_run_id": graph.active_run_id,
            "graph": WorkflowGraphReadSerializer(graph).data,
        })


class WorkflowGraphOperationsView(StrategyScopedMixin, APIView):
    """Snapshot actual de pending/open/closed del `active_run` en vivo (ver
    `workflows/execution/operations_snapshot.py`) — hidrata el tab
    "Operations" del builder al cargar/recargar la página, antes de que
    lleguen más novedades por el WS de `workflow_run_{id}`. Listas vacías
    si el grafo no tiene un run activo (nunca desplegado, o ya detenido)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        run = graph.active_run if graph is not None else None
        if run is None:
            return Response({"pending_orders": [], "open_positions": [], "closed_trades": []})
        return Response({
            "pending_orders": run.pending_orders,
            "open_positions": run.open_positions,
            "closed_trades": run.closed_trades,
        })


class WorkflowGraphContextView(StrategyScopedMixin, APIView):
    """Snapshot de solo lectura del `WorkflowRun` activo (o el más reciente si
    no hay uno activo) para el tab "Context" del modal Strategy Settings —
    ver `context_data`'s namespacing (`detectors`/`variables`/`_internal`,
    workflows/execution/engine.py + nodes/variables.py + context_ns.py).
    `_internal` deliberadamente NUNCA se expone acá: es bookkeeping interno
    del motor, no algo user-facing."""

    permission_classes = [IsAuthenticated]

    def get(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"graph_status": None, "run": None})

        run = graph.active_run or graph.runs.order_by("-created_at").first()
        if run is None:
            return Response({"graph_status": graph.status, "run": None})

        return Response({
            "graph_status": graph.status,
            "run": {
                "id": run.pk,
                "run_mode": run.run_mode,
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "is_active": graph.active_run_id == run.pk,
                "detectors": run.context_data.get("detectors", {}),
                "variables": run.context_data.get("variables", {}),
            },
        })
