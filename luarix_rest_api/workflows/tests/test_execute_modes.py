"""Arreglo de "Execute"/"Execute Cascade"/"Execute Up To" -- ver el plan
("Arreglar Execute / Execute Cascade / Execute Up To -- semántica tipo
Jupyter"). `django.test.TestCase` con DB real: `WorkflowEngine.execute()`
hace `bulk_create` de `NodeExecutionLog` y guarda `context_data`, necesita
filas reales de grafo -- no alcanza con los fakes ligeros de `_fakes.py`
(pensados para `_should_skip_node` en aislamiento).

Grafo compartido por todos los tests de esta clase:

    trigger1 (manual-trigger) -> nodeA (print) -> nodeB (print) -> nodeC (print)
    trigger2 (manual-trigger) -> nodeY (print, disabled=True) -----^ (nodeY -> nodeB)

`nodeB` tiene 2 padres a propósito (nodeA, nodeY) -- el "diamante mixto" del
plan: uno corre de verdad (nodeA), el otro nunca corre (nodeY, deshabilitado).
Escrito para escribirse y quedar listo -- NO se corre como parte de este
trabajo (a pedido explícito), queda para cuando el usuario lo indique.
"""

from datetime import datetime, timezone as dt_timezone
from unittest.mock import patch

import pandas as pd
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.core.models.market import Candle
from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.engine import WorkflowEngine
from workflows.execution.types import NodeExecutionResult
from workflows.models import NodeDefinition, WorkflowEdge, WorkflowGraph, WorkflowNode
from workflows.models.execution import (
    NodeExecutionLog,
    NodeExecutionLogStatus,
    WorkflowRun,
    WorkflowRunMode,
    WorkflowRunStatus,
)


def _stub_tick(symbol="BTCUSDT"):
    return Candle(
        symbol=symbol, timeframe="4h", open_time=datetime(2024, 1, 1, tzinfo=dt_timezone.utc),
        open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0,
    )


def _stub_df():
    return pd.DataFrame([{"date": "2024-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])


class ExecuteModesTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="execute-modes-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Execute Modes Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Execute Modes Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )

        trigger_type = NodeDefinition.objects.get(pk="manual-trigger")
        print_type = NodeDefinition.objects.get(pk="print")

        self.trigger1 = WorkflowNode.objects.create(graph=self.graph, client_id="trigger1", type=trigger_type)
        self.trigger2 = WorkflowNode.objects.create(graph=self.graph, client_id="trigger2", type=trigger_type)
        self.node_a = WorkflowNode.objects.create(graph=self.graph, client_id="nodeA", type=print_type)
        self.node_b = WorkflowNode.objects.create(graph=self.graph, client_id="nodeB", type=print_type)
        self.node_c = WorkflowNode.objects.create(graph=self.graph, client_id="nodeC", type=print_type)
        self.node_y = WorkflowNode.objects.create(graph=self.graph, client_id="nodeY", type=print_type, disabled=True)

        edges = [
            (self.trigger1, self.node_a),
            (self.node_a, self.node_b),
            (self.node_b, self.node_c),
            (self.trigger2, self.node_y),
            (self.node_y, self.node_b),
        ]
        for i, (source, target) in enumerate(edges):
            WorkflowEdge.objects.create(graph=self.graph, client_id=f"edge{i}", source_node=source, target_node=target)

        self.all_edges = list(self.graph.edges.all())

    def _statuses(self, run=None):
        run = run or self.run
        return {
            log.node.client_id: (log.status, log.error_message)
            for log in NodeExecutionLog.objects.filter(run=run).select_related("node")
        }

    # ---- Reachability: "Execute Cascade" desde un nodo intermedio ---------

    def test_cascade_from_intermediate_node_runs_only_it_and_descendants(self):
        """target_node_pk=nodeA -- debe correr nodeA/nodeB/nodeC, NUNCA
        trigger1/trigger2/nodeY (sus ancestros/hermanos). nodeB tiene un
        padre externo (nodeY) que jamás corre (disabled) -- el diamante
        mixto: como nodeA (interno, recién corrido) SÍ está en
        `state.executed_nodes`, nodeB corre normal, no se saltea (el bug
        real que atrapó la revisión del plan: chequear solo contra
        `__cached_outputs__` en vez de `state.executed_nodes` se hubiera
        confundido acá)."""
        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, None, None, None,
            mode="cascade", target_node_pk=self.node_a.pk, edges=self.all_edges,
        )
        statuses = self._statuses()
        self.assertEqual(set(statuses), {"nodeA", "nodeB", "nodeC"})
        self.assertEqual(statuses["nodeA"][0], NodeExecutionLogStatus.SUCCESS)
        self.assertEqual(statuses["nodeB"][0], NodeExecutionLogStatus.SUCCESS)
        self.assertEqual(statuses["nodeC"][0], NodeExecutionLogStatus.SUCCESS)

    def test_cascade_clicked_on_the_trigger_itself_matches_target_none_behavior(self):
        """Confirma que "Execute Cascade" clickeado SOBRE el propio trigger
        (como ya hacen `execute-cascade.spec.ts`/`paperbroker.spec.ts`/
        `on-candle.spec.ts`) produce el MISMO conjunto que un caller no-
        interactivo (`target_node_pk=None`, dispatch.py/paper_runner.py/
        manual_run.py) -- cero regresión."""
        engine_a = WorkflowEngine(self.graph)
        engine_a.execute(
            self.run, self.trigger1, None, None,
            mode="cascade", target_node_pk=self.trigger1.pk, edges=self.all_edges,
        )
        nodes_a = set(self._statuses())

        run2 = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )
        engine_b = WorkflowEngine(self.graph)
        engine_b.execute(
            run2, self.trigger1, None, None,
            mode="cascade", target_node_pk=None, edges=self.all_edges,
        )
        nodes_b = set(self._statuses(run=run2))

        self.assertEqual(nodes_a, nodes_b)
        self.assertEqual(nodes_a, {"trigger1", "nodeA", "nodeB", "nodeC"})

    # ---- Chequeo de "input faltante de un padre" ---------------------------

    def test_single_execute_on_node_with_all_parents_unrun_gets_a_clear_skip(self):
        """mode="single" sobre nodeB, sin nada cacheado -- sus 2 padres
        (nodeA, nodeY) nunca corrieron -- se saltea con un log claro, el
        executor de nodeB NUNCA se invoca."""
        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, None, None, None,
            mode="single", target_node_pk=self.node_b.pk, edges=self.all_edges,
        )
        statuses = self._statuses()
        self.assertEqual(set(statuses), {"nodeB"})
        status, message = statuses["nodeB"]
        self.assertEqual(status, NodeExecutionLogStatus.SKIPPED)
        self.assertIn("Waiting on upstream node(s) that haven't run yet", message)

    def test_single_execute_with_one_cached_parent_runs_normally(self):
        """Mismo caso, pero nodeA YA corrió en una pasada anterior (está en
        `__cached_outputs__`) -- alcanza con UN padre cacheado (no hace
        falta que TODOS lo estén) para que nodeB corra normal."""
        self.run.context_data = {"__cached_outputs__": {"nodeA": {"value": "cached"}}}
        self.run.save(update_fields=["context_data"])

        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, None, None, None,
            mode="single", target_node_pk=self.node_b.pk, edges=self.all_edges,
        )
        statuses = self._statuses()
        self.assertEqual(statuses["nodeB"][0], NodeExecutionLogStatus.SUCCESS)

    def test_production_cascade_never_applies_the_missing_input_check(self):
        """mode="cascade" SIN target_node_pk (como dispara `dispatch_candle`
        real) desde trigger2: nodeY corre en el sentido de "está en el
        camino", pero está DESHABILITADO (nunca entra a `executed_nodes`), y
        el OTRO padre de nodeB (nodeA) tampoco corrió (rama de trigger1, no
        alcanzada desde trigger2) -- el chequeo de "waiting on upstream"
        NUNCA debe activarse acá (`target_node_pk is None`): nodeB debe
        correr normal (SUCCESS, con `upstream_value` devolviendo `None`
        gracefully, el comportamiento de siempre), no SKIPPED."""
        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, self.trigger2, None, None,
            mode="cascade", target_node_pk=None, edges=self.all_edges,
        )
        statuses = self._statuses()
        self.assertEqual(set(statuses), {"trigger2", "nodeY", "nodeB", "nodeC"})
        self.assertEqual(statuses["nodeY"][0], NodeExecutionLogStatus.SKIPPED)
        self.assertEqual(statuses["nodeY"][1], "Node is disabled in graph")
        # El punto real de este test: nodeB no debe salir SKIPPED "waiting on
        # upstream" solo porque ninguno de sus padres corrió de verdad.
        self.assertEqual(statuses["nodeB"][0], NodeExecutionLogStatus.SUCCESS)

    # ---- Resolución de mercado "just-in-time" ------------------------------

    def test_resolve_trigger_data_invoked_only_for_the_actual_trigger_in_the_pass(self):
        calls = []

        def stub_resolver(node):
            calls.append(node.client_id)
            return _stub_tick(), _stub_df()

        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, self.trigger1, None, None,
            mode="cascade", target_node_pk=self.trigger1.pk, edges=self.all_edges,
            resolve_trigger_data=stub_resolver,
        )
        # Solo trigger1 es un nodo "events" en este camino -- nodeA/B/C no lo
        # son, así que el resolver debe llamarse UNA sola vez, por trigger1.
        self.assertEqual(calls, ["trigger1"])

    def test_resolve_trigger_data_never_invoked_when_no_trigger_is_in_the_pass(self):
        """El caso reportado: "Execute"/"Execute Cascade" sobre un nodo
        cualquiera (no-trigger) nunca debe llamar al resolver de mercado --
        nada en el camino lo necesita."""
        calls = []

        def stub_resolver(node):
            calls.append(node.client_id)
            return _stub_tick(), _stub_df()

        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, None, None, None,
            mode="cascade", target_node_pk=self.node_a.pk, edges=self.all_edges,
            resolve_trigger_data=stub_resolver,
        )
        self.assertEqual(calls, [])

    # ---- "Execute Up To" -- sin cambios -----------------------------------

    def test_up_to_still_runs_root_to_node_inclusive(self):
        engine = WorkflowEngine(self.graph)
        engine.execute(
            self.run, self.trigger1, None, None,
            mode="up_to", stop_at_pk=self.node_b.pk, edges=self.all_edges,
        )
        statuses = self._statuses()
        self.assertEqual(set(statuses), {"trigger1", "nodeA", "nodeB"})
        self.assertNotIn("nodeC", statuses)
        # Tampoco se activa el chequeo de "waiting on upstream" para up_to --
        # nodeB corre normal aunque su padre nodeY (fuera de esta pasada)
        # nunca haya corrido.
        self.assertEqual(statuses["nodeB"][0], NodeExecutionLogStatus.SUCCESS)


class ExecuteBacktestDispatchTests(TestCase):
    """`engine.py` debe llamar `executor.execute_backtest()` en vez de
    `executor.execute()` cuando `run.run_mode == BACKTEST`, y `execute()` en
    cualquier otro modo -- ver `base.py::NodeExecutor.execute_backtest` y su
    implementación de referencia, `SaveCandleExecutor`. Se prueba el
    despacho REAL de `engine.py` (no una copia de su lógica), parcheando
    `get_executor` para devolver un doble con ambos métodos rastreables.

    Fixture propia y mínima (un solo nodo trigger) en vez de heredar de
    `ExecuteModesTestCase` -- heredar de una `TestCase` con métodos `test_*`
    propios re-corre TODOS esos métodos también bajo esta subclase (duplica
    la suite entera), no solo comparte `setUp()`."""

    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="execute-backtest-dispatch-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Execute Backtest Dispatch Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Execute Backtest Dispatch Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )
        trigger_type = NodeDefinition.objects.get(pk="manual-trigger")
        self.trigger1 = WorkflowNode.objects.create(graph=self.graph, client_id="trigger1", type=trigger_type)
        self.all_edges = list(self.graph.edges.all())

    def _stub_executor(self):
        stub = type("_StubExecutor", (), {})()
        stub.execute = lambda node, state: NodeExecutionResult(output="live")
        stub.execute_backtest = lambda node, state: NodeExecutionResult(output="backtest")
        return stub

    def test_manual_mode_calls_execute_not_execute_backtest(self):
        stub = self._stub_executor()
        with patch("workflows.execution.engine.get_executor", return_value=stub):
            engine = WorkflowEngine(self.graph)
            state = engine.execute(
                self.run, self.trigger1, None, None,
                mode="cascade", target_node_pk=self.trigger1.pk, edges=self.all_edges,
            )
        self.assertEqual(state.node_outputs[self.trigger1.pk].output, "live")

    def test_backtest_mode_calls_execute_backtest_not_execute(self):
        self.run.run_mode = WorkflowRunMode.BACKTEST
        self.run.save(update_fields=["run_mode"])
        stub = self._stub_executor()
        with patch("workflows.execution.engine.get_executor", return_value=stub):
            engine = WorkflowEngine(self.graph)
            state = engine.execute(
                self.run, self.trigger1, None, None,
                mode="cascade", target_node_pk=self.trigger1.pk, edges=self.all_edges,
            )
        self.assertEqual(state.node_outputs[self.trigger1.pk].output, "backtest")
