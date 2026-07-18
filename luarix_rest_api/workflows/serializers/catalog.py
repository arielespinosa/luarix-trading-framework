from rest_framework import serializers

from workflows.models import NodeCategory, NodeDefinition


class NodeCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = NodeCategory
        fields = ["id", "label", "icon", "color_var"]


class NodeDefinitionSerializer(serializers.ModelSerializer):
    category = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = NodeDefinition
        fields = [
            "type", "label", "category", "tier", "icon", "description",
            "summary_key", "label_template", "inputs", "outputs", "params", "dynamic_inputs", "is_executable",
        ]
