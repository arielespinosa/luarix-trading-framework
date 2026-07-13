from rest_framework import serializers

from workflows.models import WorkflowGraphSnapshot


class WorkflowGraphSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkflowGraphSnapshot
        fields = [
            "id", "graph", "version", "status_at_snapshot", "reason",
            "nodes_json", "edges_json", "created_by", "created_at",
        ]
