import importlib
from unittest import TestCase

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase as DjangoTestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.models import NodeCategory, NodeDefinition, WorkflowGraph, WorkflowNode

# The migration module's filename starts with a digit ("0054_..."), which
# isn't a valid Python identifier -- `from workflows.migrations.0054_... import
# X` is a syntax error. `importlib` is the only way to load it directly.
_migration_0054 = importlib.import_module("workflows.migrations.0054_chart_helper_unification")
add_chart_helper_unification = _migration_0054.add_chart_helper_unification
remove_chart_helper_unification = _migration_0054.remove_chart_helper_unification


SMC_CHART_SHAPE_TYPES = (
    "swing-high", "swing-low", "bos", "choch", "equal-high", "equal-low",
    "liquidity-sweep", "bullish-ob", "bearish-ob", "demand-zone",
    "fvg-bullish", "fvg-bearish", "bullish-divergence", "bearish-divergence",
)


class ChartSubnodesCatalogTests(TestCase):
    """`Use in Chart` is a single, generic catalog marker (`node_kind=subnode`,
    no `NodeExecutor`) that the frontend uses to decide which node's real
    output feeds the builder's chart -- see the plan ("100% opt-in",
    unified in `0054_chart_helper_unification.py` from the older, separate
    `Use Candles`/`Use Indicator` pair, `0047_chart_subnodes.py`). No
    execution logic to test (there isn't any), just that the catalog shape
    is what the frontend depends on: never executable, and every node that
    can carry chart-drawable data (candles, classic indicators, AND now SMC
    detectors) exposes the same optional "chart" slot."""

    def test_chart_category_exists(self):
        category = NodeCategory.objects.get(pk="chart")
        self.assertEqual(category.label, "Chart")

    def test_use_in_chart_is_a_non_executable_subnode(self):
        node = NodeDefinition.objects.get(pk="use-in-chart")
        self.assertEqual(node.node_kind, "subnode")
        self.assertFalse(node.is_executable)
        self.assertEqual(node.category_id, "chart")
        output = next(o for o in node.outputs if o["id"] == "out")
        self.assertEqual(output.get("data_type"), "chart")

    def test_old_subnode_types_are_gone(self):
        """Regression for the unification itself -- `Use Candles`/`Use
        Indicator` must not linger alongside the new unified type (that
        would resurrect the exact ambiguity the unification was meant to
        remove, see `SubNodeAdderModal`'s pure data_type-equality filter)."""
        self.assertFalse(NodeDefinition.objects.filter(pk="use-candles").exists())
        self.assertFalse(NodeDefinition.objects.filter(pk="use-indicator").exists())

    def test_chart_bearing_nodes_expose_the_new_optional_slot(self):
        pks = ("on-candle", "get-candles", "ema", "rsi", "stochastic", "bollinger-bands") + SMC_CHART_SHAPE_TYPES
        for pk in pks:
            node = NodeDefinition.objects.get(pk=pk)
            chart_input = next((i for i in node.inputs if i.get("id") == "chart"), None)
            self.assertIsNotNone(chart_input, f"{pk} is missing the 'chart' input slot")
            self.assertTrue(chart_input.get("is_subnode_slot"))
            self.assertFalse(chart_input.get("required", True), f"{pk}'s chart slot must be optional")
            self.assertEqual(chart_input.get("data_type"), "chart")

    def test_on_candle_broker_slot_is_still_required(self):
        """The chart slot must not disturb the pre-existing required Broker
        slot (regression guard for `0015_broker_subnode.py`)."""
        node = NodeDefinition.objects.get(pk="on-candle")
        broker_input = next(i for i in node.inputs if i.get("id") == "broker")
        self.assertTrue(broker_input.get("required"))

    def test_demand_zone_origin_slot_is_still_required(self):
        """Same regression guard as above, for Demand Zone's pre-existing
        required "Origin" slot (`0046`-era) -- the new optional "chart" slot
        must be additive, not a replacement."""
        node = NodeDefinition.objects.get(pk="demand-zone")
        origin_input = next(i for i in node.inputs if i.get("id") == "origin")
        self.assertTrue(origin_input.get("required"))

    def test_excluded_smc_types_have_no_chart_slot(self):
        """hh/ll/structure-trend/fractal are executable but `deriveLiveShapes`
        has no drawing branch for them -- giving them a chart slot would be
        promising a capability that doesn't exist yet."""
        for pk in ("hh", "ll", "structure-trend", "fractal"):
            node = NodeDefinition.objects.filter(pk=pk).first()
            if node is None:
                continue
            chart_input = next((i for i in node.inputs if i.get("id") == "chart"), None)
            self.assertIsNone(chart_input, f"{pk} unexpectedly has a 'chart' slot")


class ChartHelperUnificationMigrationTests(DjangoTestCase):
    """Exercises the actual data-migration functions (not just the resulting
    catalog shape) -- the real regression this migration guards against:
    `WorkflowNode.type` is `ForeignKey(NodeDefinition, on_delete=PROTECT)`,
    so re-pointing existing nodes to the unified type BEFORE deleting the old
    catalog rows is not optional, it's the only way the delete doesn't raise
    `ProtectedError`. Manually verified once against the real dev DB (one
    real `use-candles` node, strategy graph 36) before writing this test;
    this is the automated version of that same check."""

    def setUp(self):
        User = get_user_model()
        user, _ = User.objects.get_or_create(username="chart-helper-migration-test-user", defaults={"password": "x"})
        instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        strategy = Strategy.objects.create(
            owner=user, name="Chart Helper Migration Test Strategy", symbol=instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=strategy, name="Chart Helper Migration Test Graph")

    def test_forward_repoints_existing_nodes_before_deleting_old_catalog_rows(self):
        NodeDefinition.objects.get_or_create(
            pk="use-candles",
            defaults={
                "label": "Use Candles", "category_id": "chart", "tier": "basic",
                "icon": "ChartCandlestickIcon", "description": "", "summary_key": "",
                "inputs": [], "outputs": [{"id": "out", "label": "Chart", "data_type": "chart"}],
                "params": [], "is_executable": False, "label_template": "", "node_kind": "subnode",
            },
        )
        node = WorkflowNode.objects.create(graph=self.graph, type_id="use-candles", client_id="node_x")

        add_chart_helper_unification(django_apps, None)

        node.refresh_from_db()
        self.assertEqual(node.type_id, "use-in-chart")
        self.assertFalse(NodeDefinition.objects.filter(pk="use-candles").exists())

    def test_reverse_repoints_before_deleting_the_unified_type(self):
        add_chart_helper_unification(django_apps, None)
        node = WorkflowNode.objects.create(graph=self.graph, type_id="use-in-chart", client_id="node_y")

        remove_chart_helper_unification(django_apps, None)

        node.refresh_from_db()
        self.assertIn(node.type_id, ("use-candles", "use-indicator"))
        self.assertFalse(NodeDefinition.objects.filter(pk="use-in-chart").exists())
