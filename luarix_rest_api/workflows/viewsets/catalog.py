from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from brokers.models import Broker
from workflows.execution.nodes._shared import CONCRETE_BROKER_PROVIDER
from workflows.execution.nodes.flow_control import _OPS
from workflows.models import NodeCategory, NodeDefinition, NodeGroup
from workflows.serializers.catalog import NodeCategorySerializer, NodeDefinitionSerializer, NodeGroupSerializer

# Labels para las mismas keys que `_OPS` (la única declaración real de
# operadores del nodo If) -- si se agrega un operador a `_OPS` sin agregarle
# label acá, `ConditionOperatorCatalogView` falla con un KeyError ruidoso en
# vez de desincronizarse en silencio con el frontend.
_OPERATOR_LABELS = {
    "equals": "is equal to",
    "not_equals": "is not equal to",
    "greater_than": "is greater than",
    "less_than": "is less than",
    "greater_or_equal": "is greater or equal",
    "less_or_equal": "is less or equal",
    "contains": "contains",
    "not_contains": "does not contain",
    "starts_with": "starts with",
    "ends_with": "ends with",
    "is_empty": "is empty",
    "is_not_empty": "is not empty",
}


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

        # Sub-nodo concreto de broker (binance/bitunix/kucoin) -> Broker.code
        # -- mismo mapa que ya usa `live_manager.py` para resolver la cuenta
        # en vivo, expuesto acá para que el frontend deje de mantener su
        # propia copia (`broker-account-field.tsx`).
        for definition in definitions:
            provider = CONCRETE_BROKER_PROVIDER.get(definition["type"])
            if provider:
                definition["provider_code"] = provider

        return Response({"categories": categories, "groups": groups, "definitions": definitions})


class ConditionOperatorCatalogView(APIView):
    """Solo lectura — espejo de `_OPS` en `flow_control.py` (la única
    declaración real de operadores del nodo If), para que el frontend deje
    de mantener su propia copia de las mismas keys."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response([{"id": key, "label": _OPERATOR_LABELS[key]} for key in _OPS])
