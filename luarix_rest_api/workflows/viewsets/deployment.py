from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from workflows.models import WorkflowDeployment
from workflows.serializers.deployment import WorkflowDeploymentSerializer


class WorkflowDeploymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura — auditoría generada internamente por lifecycle.py, no
    algo que un usuario cree/edite a mano."""

    serializer_class = WorkflowDeploymentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = WorkflowDeployment.objects.filter(graph__strategy__owner=self.request.user).select_related("graph")
        graph_id = self.request.query_params.get("graph")
        if graph_id:
            qs = qs.filter(graph_id=graph_id)
        return qs
