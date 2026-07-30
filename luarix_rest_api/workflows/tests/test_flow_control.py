from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import TestCase

from django.contrib.auth import get_user_model
from django.test import TestCase as DjangoTestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.engine import WorkflowEngine
from workflows.execution.nodes.flow_control import _OPS, FlowJoinExecutor, IfElseExecutor, IfExecutor, MergeExecutor, StopWorkflowExecutor
from workflows.execution.registry import get_executor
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

    def test_reason_as_expression_resolves_from_another_node(self):
        """`reason` ahora es `expression_toggle` -- confirma que un token
        `{{ $node[...] }}` referenciando el output de otro nodo (ej. un
        Numeric Threshold que arma el mensaje) se resuelve de verdad."""
        node = FakeNode(
            config={"reason": '{{ $node["risk_gate"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="risk_gate")],
        )
        state = _state_with_upstream(1, "Max drawdown reached upstream")

        with self.assertRaises(WorkflowHalt) as ctx:
            StopWorkflowExecutor().execute(node, state)

        self.assertEqual(str(ctx.exception), "Max drawdown reached upstream")

    def test_reason_unresolved_expression_falls_back_to_default_message(self):
        """Un token que no resuelve (nodo desconectado) no debe mostrar el
        texto crudo `{{ ... }}` como motivo del halt -- cae al mensaje
        default, igual que `reason` vacío."""
        node = FakeNode(config={"reason": '{{ $node["missing"].json.value }}'})

        with self.assertRaises(WorkflowHalt) as ctx:
            StopWorkflowExecutor().execute(node, make_state())

        self.assertEqual(str(ctx.exception), "Workflow halted by Stop Workflow node.")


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


class MergeExecutorTests(TestCase):
    """Unit-level: construye `ExecutionState`/`NodeExecutionResult` a mano
    con `pass_time`/`produced_at` explícitos, sin pasar por el motor real
    (esa cobertura de punta a punta vive en `MergeEngineIntegrationTests`,
    abajo)."""

    PASS_TIME = datetime(2024, 1, 1, tzinfo=dt_timezone.utc)
    OLD_TIME = datetime(2023, 6, 1, tzinfo=dt_timezone.utc)

    def _state(self, node_outputs, pass_time=None):
        state = make_state(node_outputs=node_outputs)
        state.pass_time = pass_time if pass_time is not None else self.PASS_TIME
        return state

    def test_only_includes_branches_produced_in_this_pass_by_default(self):
        """The bug found in review, verified with a real two-pass repro:
        a branch that ran in an EARLIER pass (stale `produced_at`) used to
        get silently merged in as if it arrived just now."""
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="a", target_port="a"),
            FakeEdge(source_node_id=2, client_id="b", target_port="b"),
        ])
        state = self._state({
            1: NodeExecutionResult(output="fresh", produced_at=self.PASS_TIME),
            2: NodeExecutionResult(output="stale", produced_at=self.OLD_TIME),
        })

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, ["fresh"])

    def test_include_stale_true_restores_old_carry_forward_behavior(self):
        node = FakeNode(
            config={"include_stale": True},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
            ],
        )
        state = self._state({
            1: NodeExecutionResult(output="fresh", produced_at=self.PASS_TIME),
            2: NodeExecutionResult(output="stale", produced_at=self.OLD_TIME),
        })

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, ["fresh", "stale"])

    def test_include_stale_accepts_string_true_defensively(self):
        node = FakeNode(
            config={"include_stale": "true"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="a", target_port="a")],
        )
        state = self._state({1: NodeExecutionResult(output="stale", produced_at=self.OLD_TIME)})

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, ["stale"])

    def test_branch_with_no_produced_at_is_treated_as_not_fresh(self):
        """A `NodeExecutionResult` built by hand (never went through the
        real engine) has `produced_at=None` -- must never accidentally
        count as fresh."""
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="a", target_port="a")])
        state = self._state({1: NodeExecutionResult(output="no-timestamp")})

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_missing_upstream_result_is_silently_skipped(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="a", target_port="a")])
        state = self._state({})

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_include_stale_as_expression_resolves_from_another_node(self):
        """`include_stale` ahora es `expression_toggle` -- un token
        `{{ $node[...] }}` que resuelve a un booleano real (no un string
        "true"/"false") debe seguir funcionando vía `_config_bool`. La
        referencia ("flag") necesariamente es TAMBIÉN una arista de entrada
        (la resolución de tokens está scoped a las aristas del propio nodo),
        así que su valor fresco entra al merge igual que cualquier otra rama
        -- de ahí que el resultado tenga ambos valores, no solo el de "a"."""
        node = FakeNode(
            config={"include_stale": '{{ $node["flag"].json.value }}'},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="flag", target_port="flag"),
                FakeEdge(source_node_id=2, client_id="a", target_port="a"),
            ],
        )
        state = self._state({
            1: NodeExecutionResult(output=True, produced_at=self.PASS_TIME),
            2: NodeExecutionResult(output="stale", produced_at=self.OLD_TIME),
        })

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, ["stale", True])  # "a" < "flag": stale (opted back in) then the fresh flag

    def test_include_stale_unresolved_expression_falls_back_to_false_not_crash(self):
        node = FakeNode(
            config={"include_stale": '{{ $node["missing"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="a", target_port="a")],
        )
        state = self._state({1: NodeExecutionResult(output="stale", produced_at=self.OLD_TIME)})

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, [])  # unresolved token -> include_stale falls back to False

    def test_output_order_follows_target_port_not_edge_insertion_order(self):
        """Edges are added C, then A, then B -- output must still be
        [A, B, C] (`WorkflowEdge` has no `Meta.ordering`, so `.all()`'s
        natural order can't be trusted to match port order)."""
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=3, client_id="c", target_port="c"),
            FakeEdge(source_node_id=1, client_id="a", target_port="a"),
            FakeEdge(source_node_id=2, client_id="b", target_port="b"),
        ])
        state = self._state({
            1: NodeExecutionResult(output="A", produced_at=self.PASS_TIME),
            2: NodeExecutionResult(output="B", produced_at=self.PASS_TIME),
            3: NodeExecutionResult(output="C", produced_at=self.PASS_TIME),
        })

        result = MergeExecutor().execute(node, state)

        self.assertEqual(result.output, ["A", "B", "C"])


class MergeEngineIntegrationTests(DjangoTestCase):
    """Reproduce EXACTAMENTE el repro real de la revisión: dos pasadas
    separadas sobre el MISMO `WorkflowRun` (así vive un grafo desplegado --
    `context_data` se acumula entre pasadas). Confirma que el bug real
    (rama vieja colándose en un merge de una pasada distinta) queda
    corregido por default, y que `include_stale=True` restaura el
    comportamiento anterior a propósito."""

    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="merge-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Merge Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Merge Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )

        trigger_type = NodeDefinition.objects.get(pk="manual-trigger")
        print_type = NodeDefinition.objects.get(pk="print")
        merge_type = NodeDefinition.objects.get(pk="merge")

        self.trigger_a = WorkflowNode.objects.create(graph=self.graph, client_id="triggerA", type=trigger_type)
        self.trigger_b = WorkflowNode.objects.create(graph=self.graph, client_id="triggerB", type=trigger_type)
        self.node_a = WorkflowNode.objects.create(graph=self.graph, client_id="nodeA", type=print_type)
        self.node_b = WorkflowNode.objects.create(graph=self.graph, client_id="nodeB", type=print_type)
        self.merge_node = WorkflowNode.objects.create(graph=self.graph, client_id="mergeNode", type=merge_type)

        WorkflowEdge.objects.create(graph=self.graph, client_id="e0", source_node=self.trigger_a, target_node=self.node_a)
        WorkflowEdge.objects.create(graph=self.graph, client_id="e1", source_node=self.trigger_b, target_node=self.node_b)
        WorkflowEdge.objects.create(graph=self.graph, client_id="e2", source_node=self.node_a, target_node=self.merge_node, target_port="a")
        WorkflowEdge.objects.create(graph=self.graph, client_id="e3", source_node=self.node_b, target_node=self.merge_node, target_port="b")
        self.all_edges = list(self.graph.edges.all())

    def _merge_output(self):
        log = NodeExecutionLog.objects.filter(run=self.run, node=self.merge_node).latest("id")
        return log.output

    def test_stale_branch_excluded_by_default_across_separate_passes(self):
        engine = WorkflowEngine(self.graph)

        engine.execute(self.run, self.trigger_a, None, None, edges=self.all_edges)
        self.assertEqual(self._merge_output(), [True])

        NodeExecutionLog.objects.filter(run=self.run).delete()
        self.run.refresh_from_db()
        engine.execute(self.run, self.trigger_b, None, None, edges=self.all_edges)

        self.assertEqual(self._merge_output(), [True])  # only nodeB's fresh output, nodeA's stale one excluded

    def test_include_stale_true_keeps_the_old_carry_forward_behavior(self):
        self.merge_node.config = {"include_stale": True}
        self.merge_node.save(update_fields=["config"])
        engine = WorkflowEngine(self.graph)

        engine.execute(self.run, self.trigger_a, None, None, edges=self.all_edges)
        NodeExecutionLog.objects.filter(run=self.run).delete()
        self.run.refresh_from_db()
        engine.execute(self.run, self.trigger_b, None, None, edges=self.all_edges)

        self.assertEqual(self._merge_output(), [True, True])  # nodeA's stale value opted back in


class FlowJoinExecutorTests(TestCase):
    """Unit-level, mismo patrón que `MergeExecutorTests`: construye
    `ExecutionState`/`NodeExecutionResult` a mano con `pass_time`/
    `produced_at` explícitos."""

    PASS_TIME = datetime(2024, 1, 1, tzinfo=dt_timezone.utc)
    OLD_TIME = datetime(2023, 6, 1, tzinfo=dt_timezone.utc)

    def _state(self, node_outputs, pass_time=None):
        state = make_state(node_outputs=node_outputs)
        state.pass_time = pass_time if pass_time is not None else self.PASS_TIME
        return state

    def test_no_edges_is_false(self):
        node = FakeNode(incoming_edges=[])
        result = FlowJoinExecutor().execute(node, self._state({}))
        self.assertFalse(result.output)

    def test_all_branches_fresh_and_truthy_opens_the_gate(self):
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="a", target_port="a"),
            FakeEdge(source_node_id=2, client_id="b", target_port="b"),
        ])
        state = self._state({
            1: NodeExecutionResult(output=True, produced_at=self.PASS_TIME),
            2: NodeExecutionResult(output=True, produced_at=self.PASS_TIME),
        })
        result = FlowJoinExecutor().execute(node, state)
        self.assertTrue(result.output)

    def test_one_branch_stale_keeps_the_gate_closed(self):
        """The bug found in review, verified with a real two-pass repro:
        an AND-gate used to open even when only ONE branch actually ran
        this pass, as long as the OTHER branch had ever been truthy at
        some point in the run's history."""
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="a", target_port="a"),
            FakeEdge(source_node_id=2, client_id="b", target_port="b"),
        ])
        state = self._state({
            1: NodeExecutionResult(output=True, produced_at=self.OLD_TIME),  # stale
            2: NodeExecutionResult(output=True, produced_at=self.PASS_TIME),  # fresh
        })
        result = FlowJoinExecutor().execute(node, state)
        self.assertFalse(result.output)

    def test_one_branch_missing_keeps_the_gate_closed(self):
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="a", target_port="a"),
            FakeEdge(source_node_id=2, client_id="b", target_port="b"),
        ])
        state = self._state({1: NodeExecutionResult(output=True, produced_at=self.PASS_TIME)})
        result = FlowJoinExecutor().execute(node, state)
        self.assertFalse(result.output)

    def test_fresh_but_falsy_branch_keeps_the_gate_closed(self):
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="a", target_port="a"),
            FakeEdge(source_node_id=2, client_id="b", target_port="b"),
        ])
        state = self._state({
            1: NodeExecutionResult(output=True, produced_at=self.PASS_TIME),
            2: NodeExecutionResult(output=False, produced_at=self.PASS_TIME),
        })
        result = FlowJoinExecutor().execute(node, state)
        self.assertFalse(result.output)

    def test_branch_with_no_produced_at_is_treated_as_not_fresh(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="a", target_port="a")])
        state = self._state({1: NodeExecutionResult(output=True)})
        result = FlowJoinExecutor().execute(node, state)
        self.assertFalse(result.output)


class FlowJoinEngineIntegrationTests(DjangoTestCase):
    """Reproduce EXACTAMENTE el repro real de la revisión: dos pasadas
    separadas sobre el MISMO `WorkflowRun`. Confirma que el AND-gate ya NO
    se abre falsamente cuando solo UNA rama corrió en la pasada actual."""

    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="flowjoin-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="FlowJoin Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="FlowJoin Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )

        trigger_type = NodeDefinition.objects.get(pk="manual-trigger")
        print_type = NodeDefinition.objects.get(pk="print")
        join_type = NodeDefinition.objects.get(pk="flow-join")

        self.trigger_a = WorkflowNode.objects.create(graph=self.graph, client_id="triggerA", type=trigger_type)
        self.trigger_b = WorkflowNode.objects.create(graph=self.graph, client_id="triggerB", type=trigger_type)
        self.node_a = WorkflowNode.objects.create(graph=self.graph, client_id="nodeA", type=print_type)
        self.node_b = WorkflowNode.objects.create(graph=self.graph, client_id="nodeB", type=print_type)
        self.join_node = WorkflowNode.objects.create(graph=self.graph, client_id="joinNode", type=join_type)

        WorkflowEdge.objects.create(graph=self.graph, client_id="e0", source_node=self.trigger_a, target_node=self.node_a)
        WorkflowEdge.objects.create(graph=self.graph, client_id="e1", source_node=self.trigger_b, target_node=self.node_b)
        WorkflowEdge.objects.create(graph=self.graph, client_id="e2", source_node=self.node_a, target_node=self.join_node, target_port="a")
        WorkflowEdge.objects.create(graph=self.graph, client_id="e3", source_node=self.node_b, target_node=self.join_node, target_port="b")
        self.all_edges = list(self.graph.edges.all())

    def _join_output(self):
        log = NodeExecutionLog.objects.filter(run=self.run, node=self.join_node).latest("id")
        return log.output

    def test_gate_stays_closed_when_only_one_branch_runs_this_pass(self):
        engine = WorkflowEngine(self.graph)

        engine.execute(self.run, self.trigger_a, None, None, edges=self.all_edges)
        self.assertFalse(self._join_output())  # only "a" ran so far, "b" never did

        NodeExecutionLog.objects.filter(run=self.run).delete()
        self.run.refresh_from_db()
        engine.execute(self.run, self.trigger_b, None, None, edges=self.all_edges)

        self.assertFalse(self._join_output())  # "a" is now stale, "b" alone isn't enough

    def test_gate_opens_when_both_branches_run_in_the_same_pass(self):
        WorkflowEdge.objects.create(
            graph=self.graph, client_id="e4", source_node=self.trigger_a, target_node=self.node_b,
        )
        engine = WorkflowEngine(self.graph)
        engine.execute(self.run, self.trigger_a, None, None, edges=list(self.graph.edges.all()))

        self.assertTrue(self._join_output())


class IfElseExecutorTests(TestCase):
    """`if-else` es un alias funcional de `if` (mismos params/puertos,
    confirmado en la revisión) -- estos tests confirman la ÚNICA cosa que
    de verdad cambió: el registro bajo su propio `type_key`, no la lógica
    de evaluación en sí (ya cubierta a fondo por `IfExecutorConditionEvaluationTests`)."""

    def test_registered_under_its_own_type_key(self):
        executor = get_executor("if-else")
        self.assertIsNotNone(executor)
        self.assertIsInstance(executor, IfElseExecutor)
        self.assertIsInstance(executor, IfExecutor)

    def test_behaves_identically_to_if_for_the_same_config(self):
        node = FakeNode(config={"cond_count": 1, "cond_0_left": "5", "cond_0_operator": "equals", "cond_0_right": "5"})
        result = IfElseExecutor().execute(node, make_state())

        self.assertTrue(result.output["result"])
        self.assertEqual(len(result.output["conditions"]), 1)

    def test_blank_cond_count_does_not_crash_here_either(self):
        """Mismo fix que `if` -- `IfElseExecutor` hereda `execute()` sin
        reimplementarlo, así que el fix de `cond_count=""` ya aplica acá
        también, sin código adicional."""
        node = FakeNode(config={"cond_count": "", "cond_0_left": "1", "cond_0_operator": "equals", "cond_0_right": "1"})
        result = IfElseExecutor().execute(node, make_state())

        self.assertTrue(result.output["result"])
