from unittest import TestCase

from django.contrib.auth import get_user_model
from django.test import TestCase as DjangoTestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.engine import WorkflowEngine
from workflows.execution.nodes.flow_control import _OPS, IfExecutor, StopWorkflowExecutor
from workflows.execution.types import ExecutionState, NodeExecutionResult, WorkflowHalt
from workflows.models import NodeDefinition, WorkflowEdge, WorkflowGraph, WorkflowNode
from workflows.models.execution import NodeExecutionLog, NodeExecutionLogStatus, WorkflowRun, WorkflowRunMode, WorkflowRunStatus
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


def _state_with_upstream(node_id, output):
    return make_state(node_outputs={node_id: NodeExecutionResult(output=output)})


class IfExecutorConditionEvaluationTests(TestCase):
    def test_single_condition_true(self):
        node = FakeNode(config={"cond_count": 1, "cond_0_left": "5", "cond_0_operator": "equals", "cond_0_right": "5"})
        result = IfExecutor().execute(node, make_state())

        self.assertTrue(result.output["result"])
        self.assertEqual(len(result.output["conditions"]), 1)

    def test_single_condition_false(self):
        node = FakeNode(config={"cond_count": 1, "cond_0_left": "5", "cond_0_operator": "equals", "cond_0_right": "6"})
        result = IfExecutor().execute(node, make_state())

        self.assertFalse(result.output["result"])

    def test_blank_cond_count_string_falls_back_to_default_instead_of_crashing(self):
        """A number field cleared in the frontend saves as `""`, not an
        absent key -- `.get("cond_count", 1)` would NOT catch this (the key
        IS present), so `int("")` used to crash uncaught here, halting the
        rest of the pass for the single most commonly used node type."""
        node = FakeNode(config={"cond_count": "", "cond_0_left": "1", "cond_0_operator": "equals", "cond_0_right": "1"})
        result = IfExecutor().execute(node, make_state())

        self.assertTrue(result.output["result"])
        self.assertEqual(len(result.output["conditions"]), 1)

    def test_missing_cond_count_defaults_to_one_condition(self):
        node = FakeNode(config={"cond_0_left": "1", "cond_0_operator": "equals", "cond_0_right": "1"})
        result = IfExecutor().execute(node, make_state())

        self.assertTrue(result.output["result"])
        self.assertEqual(len(result.output["conditions"]), 1)

    def test_and_logic_requires_every_condition(self):
        node = FakeNode(config={
            "cond_count": 2, "logic": "and",
            "cond_0_left": "5", "cond_0_operator": "equals", "cond_0_right": "5",
            "cond_1_left": "3", "cond_1_operator": "equals", "cond_1_right": "4",
        })
        result = IfExecutor().execute(node, make_state())

        self.assertFalse(result.output["result"])

    def test_or_logic_needs_only_one_condition(self):
        node = FakeNode(config={
            "cond_count": 2, "logic": "or",
            "cond_0_left": "5", "cond_0_operator": "equals", "cond_0_right": "5",
            "cond_1_left": "3", "cond_1_operator": "equals", "cond_1_right": "4",
        })
        result = IfExecutor().execute(node, make_state())

        self.assertTrue(result.output["result"])

    def test_unknown_operator_evaluates_to_false_without_crashing(self):
        node = FakeNode(config={"cond_count": 1, "cond_0_left": "1", "cond_0_operator": "bogus_op", "cond_0_right": "1"})
        result = IfExecutor().execute(node, make_state())

        self.assertFalse(result.output["result"])

    def test_incomparable_types_evaluate_to_false_without_crashing(self):
        """`greater_than` between a non-numeric string and a number raises
        `TypeError` in Python -- must degrade to `False`, never bubble up."""
        node = FakeNode(config={"cond_count": 1, "cond_0_left": "abc", "cond_0_operator": "greater_than", "cond_0_right": "5"})
        result = IfExecutor().execute(node, make_state())

        self.assertFalse(result.output["result"])

    def test_legacy_dollar_reference_resolves_against_upstream_dict(self):
        node = FakeNode(
            config={"cond_count": 1, "cond_0_left": "${price}", "cond_0_operator": "greater_than", "cond_0_right": "100"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="c1")],
        )
        state = _state_with_upstream(1, {"price": 150.0})

        result = IfExecutor().execute(node, state)

        self.assertTrue(result.output["result"])
        self.assertEqual(result.output["upstream"], {"price": 150.0})

    def test_details_report_exactly_one_entry_per_condition_not_duplicated_work(self):
        node = FakeNode(config={
            "cond_count": 3,
            "cond_0_left": "1", "cond_0_operator": "equals", "cond_0_right": "1",
            "cond_1_left": "2", "cond_1_operator": "equals", "cond_1_right": "2",
            "cond_2_left": "3", "cond_2_operator": "equals", "cond_2_right": "3",
        })
        result = IfExecutor().execute(node, make_state())

        self.assertEqual(len(result.output["conditions"]), 3)
        for detail in result.output["conditions"]:
            self.assertTrue(detail.endswith("-> True"))


class OperatorCorrectnessTests(TestCase):
    """Direct tests of every `_OPS` entry -- the user explicitly asked to
    confirm all 12 operators from the Operator combobox actually work
    correctly, not just that they don't crash."""

    def test_equals(self):
        self.assertTrue(_OPS["equals"](5.0, 5.0))
        self.assertFalse(_OPS["equals"](5.0, 6.0))

    def test_not_equals(self):
        self.assertTrue(_OPS["not_equals"](5.0, 6.0))
        self.assertFalse(_OPS["not_equals"](5.0, 5.0))

    def test_greater_than(self):
        self.assertTrue(_OPS["greater_than"](10.0, 5.0))
        self.assertFalse(_OPS["greater_than"](5.0, 10.0))

    def test_less_than(self):
        self.assertTrue(_OPS["less_than"](5.0, 10.0))
        self.assertFalse(_OPS["less_than"](10.0, 5.0))

    def test_greater_or_equal(self):
        self.assertTrue(_OPS["greater_or_equal"](5.0, 5.0))
        self.assertTrue(_OPS["greater_or_equal"](6.0, 5.0))
        self.assertFalse(_OPS["greater_or_equal"](4.0, 5.0))

    def test_less_or_equal(self):
        self.assertTrue(_OPS["less_or_equal"](5.0, 5.0))
        self.assertTrue(_OPS["less_or_equal"](4.0, 5.0))
        self.assertFalse(_OPS["less_or_equal"](6.0, 5.0))

    def test_contains(self):
        self.assertTrue(_OPS["contains"]("BTCUSDT", "USDT"))
        self.assertFalse(_OPS["contains"]("BTCUSDT", "ETH"))

    def test_not_contains(self):
        self.assertTrue(_OPS["not_contains"]("BTCUSDT", "ETH"))
        self.assertFalse(_OPS["not_contains"]("BTCUSDT", "USDT"))

    def test_starts_with(self):
        self.assertTrue(_OPS["starts_with"]("BTCUSDT", "BTC"))
        self.assertFalse(_OPS["starts_with"]("BTCUSDT", "USDT"))

    def test_ends_with(self):
        self.assertTrue(_OPS["ends_with"]("BTCUSDT", "USDT"))
        self.assertFalse(_OPS["ends_with"]("BTCUSDT", "BTC"))

    def test_is_empty_true_cases(self):
        self.assertTrue(_OPS["is_empty"](None, None))
        self.assertTrue(_OPS["is_empty"]("", None))
        self.assertTrue(_OPS["is_empty"](0, None))
        self.assertTrue(_OPS["is_empty"](0.0, None))
        self.assertTrue(_OPS["is_empty"]([], None))
        self.assertTrue(_OPS["is_empty"]({}, None))

    def test_is_empty_false_cases(self):
        self.assertFalse(_OPS["is_empty"]("BTCUSDT", None))
        self.assertFalse(_OPS["is_empty"](5.0, None))
        self.assertFalse(_OPS["is_empty"]([1, 2], None))

    def test_is_empty_boolean_false_is_never_empty(self):
        """The bug found in review: `False == 0` in Python, so before the
        fix `is_empty(False)` incorrectly returned `True` -- a legitimate
        boolean `False` (e.g. a gate that ran and produced a real negative
        result) is a fully-present value, never "empty"."""
        self.assertFalse(_OPS["is_empty"](False, None))
        self.assertFalse(_OPS["is_empty"](True, None))

    def test_is_not_empty_true_cases(self):
        self.assertTrue(_OPS["is_not_empty"]("BTCUSDT", None))
        self.assertTrue(_OPS["is_not_empty"](5.0, None))
        self.assertTrue(_OPS["is_not_empty"]([1, 2], None))

    def test_is_not_empty_false_cases(self):
        self.assertFalse(_OPS["is_not_empty"](None, None))
        self.assertFalse(_OPS["is_not_empty"]("", None))
        self.assertFalse(_OPS["is_not_empty"](0, None))
        self.assertFalse(_OPS["is_not_empty"]([], None))

    def test_is_not_empty_boolean_is_always_not_empty(self):
        self.assertTrue(_OPS["is_not_empty"](False, None))
        self.assertTrue(_OPS["is_not_empty"](True, None))


class StopWorkflowExecutorTests(TestCase):
    def test_raises_workflow_halt_with_default_message_when_no_reason_configured(self):
        node = FakeNode(config={})
        with self.assertRaises(WorkflowHalt) as ctx:
            StopWorkflowExecutor().execute(node, make_state())

        self.assertEqual(str(ctx.exception), "Workflow halted by Stop Workflow node.")

    def test_blank_reason_string_falls_back_to_default_message(self):
        node = FakeNode(config={"reason": ""})
        with self.assertRaises(WorkflowHalt) as ctx:
            StopWorkflowExecutor().execute(node, make_state())

        self.assertEqual(str(ctx.exception), "Workflow halted by Stop Workflow node.")

    def test_configured_reason_is_used_as_the_halt_message(self):
        node = FakeNode(config={"reason": "Max daily drawdown reached"})
        with self.assertRaises(WorkflowHalt) as ctx:
            StopWorkflowExecutor().execute(node, make_state())

        self.assertEqual(str(ctx.exception), "Max daily drawdown reached")


class StopWorkflowEngineIntegrationTests(DjangoTestCase):
    """`django.test.TestCase` con DB real -- `WorkflowEngine.execute()` hace
    `bulk_create`/`save` de verdad, no alcanza con los fakes ligeros (mismo
    criterio que `test_execute_modes.py`). Cubre el fix real de esta
    revisión: `engine.py` debe loguear el mensaje REAL de `WorkflowHalt`
    (incluyendo el `reason` configurado), no un texto hardcodeado, y ningún
    nodo corriente abajo de `stop-workflow` debe correr ni loguearse."""

    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="stop-workflow-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Stop Workflow Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Stop Workflow Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )

        trigger_type = NodeDefinition.objects.get(pk="manual-trigger")
        stop_type = NodeDefinition.objects.get(pk="stop-workflow")
        print_type = NodeDefinition.objects.get(pk="print")

        self.trigger = WorkflowNode.objects.create(graph=self.graph, client_id="trigger", type=trigger_type)
        self.stop_node = WorkflowNode.objects.create(graph=self.graph, client_id="stop", type=stop_type)
        self.downstream = WorkflowNode.objects.create(graph=self.graph, client_id="downstream", type=print_type)

        WorkflowEdge.objects.create(graph=self.graph, client_id="e0", source_node=self.trigger, target_node=self.stop_node)
        WorkflowEdge.objects.create(graph=self.graph, client_id="e1", source_node=self.stop_node, target_node=self.downstream)
        self.all_edges = list(self.graph.edges.all())

    def _logs(self):
        return {
            log.node.client_id: (log.status, log.error_message)
            for log in NodeExecutionLog.objects.filter(run=self.run).select_related("node")
        }

    def test_default_reason_produces_generic_logged_message(self):
        engine = WorkflowEngine(self.graph)
        engine.execute(self.run, self.trigger, None, None, edges=self.all_edges)

        logs = self._logs()
        self.assertEqual(logs["stop"], (NodeExecutionLogStatus.SKIPPED, "Workflow halted by Stop Workflow node."))

    def test_configured_reason_is_the_message_actually_logged(self):
        """The real fix under review: before it, `engine.py` discarded
        whatever `WorkflowHalt` was raised with and always logged its own
        hardcoded string, regardless of a configured `reason`."""
        self.stop_node.config = {"reason": "Max daily drawdown reached"}
        self.stop_node.save(update_fields=["config"])

        engine = WorkflowEngine(self.graph)
        engine.execute(self.run, self.trigger, None, None, edges=self.all_edges)

        logs = self._logs()
        self.assertEqual(logs["stop"], (NodeExecutionLogStatus.SKIPPED, "Max daily drawdown reached"))

    def test_downstream_node_never_runs_or_gets_logged(self):
        engine = WorkflowEngine(self.graph)
        engine.execute(self.run, self.trigger, None, None, edges=self.all_edges)

        logs = self._logs()
        self.assertNotIn("downstream", logs)
