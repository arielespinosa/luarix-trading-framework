from unittest import TestCase

from workflows.models import NodeCategory, NodeDefinition


class ChartSubnodesCatalogTests(TestCase):
    """`Use Candles`/`Use Indicator` are pure catalog markers (`node_kind=
    subnode`, no `NodeExecutor`) that the frontend uses to decide which
    node's real output feeds the builder's chart -- see the plan
    ("100% opt-in", `0047_chart_subnodes.py`). No execution logic to test
    (there isn't any), just that the catalog shape is what the frontend
    depends on: never executable, and the 6 real nodes that can carry chart
    data expose the new optional "chart" slot."""

    def test_chart_category_exists(self):
        category = NodeCategory.objects.get(pk="chart")
        self.assertEqual(category.label, "Chart")

    def test_use_candles_and_use_indicator_are_non_executable_subnodes(self):
        for pk in ("use-candles", "use-indicator"):
            node = NodeDefinition.objects.get(pk=pk)
            self.assertEqual(node.node_kind, "subnode")
            self.assertFalse(node.is_executable)
            self.assertEqual(node.category_id, "chart")

    def test_chart_bearing_nodes_expose_the_new_optional_slot(self):
        for pk in ("on-candle", "get-candles", "ema", "rsi", "stochastic", "bollinger-bands"):
            node = NodeDefinition.objects.get(pk=pk)
            chart_input = next((i for i in node.inputs if i.get("id") == "chart"), None)
            self.assertIsNotNone(chart_input, f"{pk} is missing the 'chart' input slot")
            self.assertTrue(chart_input.get("is_subnode_slot"))
            self.assertFalse(chart_input.get("required", True), f"{pk}'s chart slot must be optional")

    def test_on_candle_broker_slot_is_still_required(self):
        """The new optional chart slot must not disturb the pre-existing
        required Broker slot (regression guard for `0015_broker_subnode.py`)."""
        node = NodeDefinition.objects.get(pk="on-candle")
        broker_input = next(i for i in node.inputs if i.get("id") == "broker")
        self.assertTrue(broker_input.get("required"))
