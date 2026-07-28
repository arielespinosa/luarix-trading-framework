from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from workflows.models import NodeDocumentation


class NodeDocsView(APIView):
    """Devuelve la documentación Markdown de un tipo de nodo."""

    permission_classes = [IsAuthenticated]

    def get(self, request, node_type: str):
        try:
            doc = NodeDocumentation.objects.get(node_type_id=node_type)
        except NodeDocumentation.DoesNotExist:
            return Response({"detail": "No documentation found for this node type."}, status=404)
        return Response({
            "node_type": doc.node_type_id,
            "sections": doc.sections,
            "tags": doc.tags,
            "version": doc.version,
            "media": doc.media.url if doc.media else None,
            "order": doc.order,
        })
