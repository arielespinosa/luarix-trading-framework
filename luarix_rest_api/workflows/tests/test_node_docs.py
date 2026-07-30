from django.test import TestCase

from workflows.models import NODE_DOC_SECTION_KEYS, NodeDefinition, NodeDocumentation
from workflows.viewsets.node_docs import NodeDocsView


class NodeDocsViewTests(TestCase):
    def _get(self, node_type: str):
        view = NodeDocsView()
        return view.get(request=None, node_type=node_type)

    def test_returns_sections_tags_version_for_a_documented_node(self):
        # Cualquier fila todavía no tocada por la revisión nodo-a-nodo rigurosa
        # (version="0", marcador deliberado del usuario, no el default "1.0"
        # del modelo) -- elegida dinámicamente en vez de hardcodear un
        # type_id puntual, que quedaba stale cada vez que se cerraba un nodo
        # más (ya pasó dos veces: bullish-ob y fvg-bullish).
        not_yet_reviewed = NodeDocumentation.objects.filter(version="0").first()
        self.assertIsNotNone(not_yet_reviewed, "no debería quedar el catálogo entero en version='1'")

        response = self._get(not_yet_reviewed.node_type_id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["node_type"], not_yet_reviewed.node_type_id)
        self.assertEqual(set(response.data["sections"].keys()), set(NODE_DOC_SECTION_KEYS))
        self.assertEqual(response.data["tags"], [])
        self.assertEqual(response.data["version"], "0")
        self.assertIsNone(response.data["media"])

    def test_every_node_definition_has_a_documentation_row(self):
        """Backfill de la migración -- ver el plan de documentación por
        tabs: los 309 tipos del catálogo deben tener fila, sin excepción."""
        documented = set(NodeDocumentation.objects.values_list("node_type_id", flat=True))
        all_types = set(NodeDefinition.objects.values_list("type", flat=True))
        self.assertEqual(all_types - documented, set())

    def test_returns_custom_sections_when_set(self):
        doc = NodeDocumentation.objects.get(node_type_id="ema")
        doc.sections = {**doc.sections, "description": "## EMA\n\nExponential moving average."}
        doc.tags = ["Indicator"]
        doc.save(update_fields=["sections", "tags"])

        response = self._get("ema")

        self.assertEqual(response.data["sections"]["description"], "## EMA\n\nExponential moving average.")
        self.assertEqual(response.data["tags"], ["Indicator"])

    def test_missing_node_type_returns_404(self):
        response = self._get("does-not-exist")
        self.assertEqual(response.status_code, 404)
