from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from brokers.models import Broker
from workflows.models import NodeCategory, NodeDefinition, NodeGroup
from workflows.serializers.catalog import NodeCategorySerializer, NodeDefinitionSerializer, NodeGroupSerializer


class NodeCatalogView(APIView):
    """Solo lectura — catálogo completo de categorías/tipos de nodo para la
    paleta del constructor visual. `is_executable` le dice al frontend qué
    nodos son solo visibles (sin NodeExecutor real detrás, quedan SKIPPED en
    ejecución) vs. arrastrables al grafo de verdad."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        categories = NodeCategorySerializer(NodeCategory.objects.all(), many=True).data
        groups = NodeGroupSerializer(NodeGroup.objects.all(), many=True).data
        definitions = NodeDefinitionSerializer(
            NodeDefinition.objects.select_related("category", "group").all(), many=True
        ).data

        # El param "exchange" (market-stream/ticker) refleja el catálogo real
        # de brokers en vez de la lista estática del fixture, para que nunca
        # quede desincronizado si se agrega/desactiva un broker.
        broker_options = [
            {"label": broker.label, "value": broker.code}
            for broker in Broker.objects.filter(is_active=True).order_by("label")
        ]
        for definition in definitions:
            for param in definition["params"]:
                if param.get("key") == "exchange":
                    param["options"] = broker_options

        return Response({"categories": categories, "groups": groups, "definitions": definitions})
