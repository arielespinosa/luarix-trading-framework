from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated

from workflows.models import WorkflowGraphSnapshot
from workflows.serializers.snapshot import WorkflowGraphSnapshotSerializer


class WorkflowGraphSnapshotViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Solo lectura — son snapshots generados internamente (deploy/PUT
    destructivo), no algo que un usuario cree/edite a mano."""

    serializer_class = WorkflowGraphSnapshotSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = WorkflowGraphSnapshot.objects.filter(graph__strategy__owner=self.request.user).select_related("graph")
        graph_id = self.request.query_params.get("graph")
        if graph_id:
            qs = qs.filter(graph_id=graph_id)
        return qs
