from rest_framework import serializers

from workflows.models import NodeCategory, NodeDefinition, NodeGroup


class NodeCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = NodeCategory
        fields = ["id", "label", "icon", "color_var"]


class NodeGroupSerializer(serializers.ModelSerializer):
    category = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = NodeGroup
        fields = ["id", "label", "category", "icon", "color_var"]


class NodeDefinitionSerializer(serializers.ModelSerializer):
    category = serializers.PrimaryKeyRelatedField(read_only=True)
    group = serializers.PrimaryKeyRelatedField(read_only=True, allow_null=True)

    class Meta:
        model = NodeDefinition
        fields = [
            "type", "label", "category", "group", "tier", "icon", "description",
            "summary_key", "label_template", "inputs", "outputs", "params", "dynamic_inputs", "is_executable",
            "node_kind",
        ]
