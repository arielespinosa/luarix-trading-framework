from rest_framework import serializers

from workflows.models import WorkflowDeployment


class WorkflowDeploymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkflowDeployment
        fields = [
            "id", "graph", "action", "performed_by", "validation_errors",
            "resulting_run", "snapshot", "created_at",
        ]
