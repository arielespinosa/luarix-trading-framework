from django.test import TestCase

from workflows.execution.nodes.flow_control import _OPS
from workflows.viewsets.catalog import ConditionOperatorCatalogView


class ConditionOperatorCatalogViewTests(TestCase):
    def _get(self):
        view = ConditionOperatorCatalogView()
        return view.get(request=None)

    def test_returns_exactly_the_ops_keys(self):
        response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual([entry["id"] for entry in response.data], list(_OPS.keys()))

    def test_every_entry_has_a_non_empty_label(self):
        response = self._get()

        for entry in response.data:
            self.assertTrue(entry["label"])
