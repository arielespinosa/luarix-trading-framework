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

        result = self._ACTIONS[action](graph, performed_by=request.user)
        if result:  # solo deploy/resume devuelven algo, y solo si falló la validación
            return Response({"errors": result}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        graph.refresh_from_db()
        return Response({"status": graph.status, "graph": WorkflowGraphReadSerializer(graph).data})
