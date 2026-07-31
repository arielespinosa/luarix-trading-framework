"""Cobertura de `workflows/execution/validation.py::unresolvable_get_candles_timeframe_errors`
-- el hueco real que motivó esto: un `get-candles` con `timeframe` en
blanco, colgado SOLO de un trigger que no es `on-candle` (el único con
`timeframe` propio), degradaba en silencio a `GetCandlesExecutor`'s
fallback `"4h"` en tiempo de ejecución, y `enumerate_candle_needs` tampoco
le garantizaba ninguna cobertura -- ver el plan de perf de backtesting."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.validation import unresolvable_get_candles_timeframe_errors
from workflows.models import NodeDefinition, WorkflowEdge, WorkflowGraph, WorkflowNode


class UnresolvableGetCandlesTimeframeErrorsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="tf-validation-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="TF Validation Strategy", symbol=self.instrument, capital=1000.0,
            start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="TF Validation Graph")

    def _node(self, type_id, config=None, client_id=None):
        return WorkflowNode.objects.create(
            graph=self.graph, client_id=client_id or type_id, type=NodeDefinition.objects.get(pk=type_id),
            config=config or {},
        )

    def _edge(self, source, target, target_port="in"):
        return WorkflowEdge.objects.create(
            graph=self.graph, client_id=f"e-{source.pk}-{target.pk}",
            source_node=source, target_node=target, target_port=target_port,
        )

    def test_blank_timeframe_reachable_only_from_manual_trigger_is_blocked(self):
        trigger = self._node("manual-trigger")
        get_candles = self._node("get-candles")
        self._edge(trigger, get_candles)

        errors = unresolvable_get_candles_timeframe_errors(self.graph)

        self.assertEqual(len(errors), 1)
        self.assertIn("Timeframe", errors[0])

    def test_blank_timeframe_reachable_from_on_candle_is_not_blocked(self):
        trigger = self._node("on-candle", config={"timeframe": "4h"})
        get_candles = self._node("get-candles")
        self._edge(trigger, get_candles)

        self.assertEqual(unresolvable_get_candles_timeframe_errors(self.graph), [])

    def test_explicit_timeframe_is_never_blocked_regardless_of_trigger(self):
        trigger = self._node("manual-trigger")
        get_candles = self._node("get-candles", config={"timeframe": "1h"})
        self._edge(trigger, get_candles)

        self.assertEqual(unresolvable_get_candles_timeframe_errors(self.graph), [])

    def test_reachable_from_both_manual_and_on_candle_is_not_blocked(self):
        """Alcanza con que UN camino resuelva -- el nodo hereda lo que sea
        que lo dispare, y el camino `on-candle` sí trae un timeframe real."""
        manual_trigger = self._node("manual-trigger", client_id="manual")
        on_candle_trigger = self._node("on-candle", config={"timeframe": "1h"}, client_id="on-candle")
        get_candles = self._node("get-candles")
        self._edge(manual_trigger, get_candles)
        self._edge(on_candle_trigger, get_candles)

        self.assertEqual(unresolvable_get_candles_timeframe_errors(self.graph), [])

    def test_disconnected_get_candles_with_blank_timeframe_is_blocked(self):
        """Sin ningún trigger alcanzándolo -- ni siquiera un `on-candle` --
        tampoco hay forma de resolver su timeframe."""
        self._node("get-candles")

        errors = unresolvable_get_candles_timeframe_errors(self.graph)

        self.assertEqual(len(errors), 1)

    def test_no_get_candles_nodes_returns_no_errors(self):
        self._node("manual-trigger")
        self.assertEqual(unresolvable_get_candles_timeframe_errors(self.graph), [])

    def test_multiple_unresolvable_nodes_each_get_their_own_error(self):
        trigger = self._node("manual-trigger")
        gc1 = self._node("get-candles", client_id="gc1")
        gc2 = self._node("get-candles", client_id="gc2")
        self._edge(trigger, gc1)
        self._edge(trigger, gc2)

        errors = unresolvable_get_candles_timeframe_errors(self.graph)

        self.assertEqual(len(errors), 2)
