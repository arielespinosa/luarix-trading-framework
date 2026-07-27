from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

import pandas as pd
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.registry import get_executor
from workflows.execution.types import ExecutionState
from workflows.models import NodeDefinition, NodeExecutionLog, WorkflowGraph, WorkflowNode
from workflows.viewsets.node_execution import WorkflowNodePreviewView

"""`WorkflowNodePreviewView` -- el botón "Play" del chart: corre UN nodo
indicador/SMC con su configuración real, SIN pasar por `WorkflowEngine.
execute()` (que es lo único que escribe `NodeExecutionLog`/muta
`context_data`/`graph.active_run`). Las pruebas clave son justamente esas
tres ausencias, más que el resultado numérico en sí -- el resultado se
prueba comparándolo con una llamada directa al MISMO executor, no
recalculando la matemática a mano."""


def _stub_df():
    base = datetime(2024, 1, 1, tzinfo=dt_timezone.utc)
    rows = [
        {"date": base + timedelta(hours=i), "open": 100 + i, "high": 101 + i,
         "low": 99 + i, "close": 100 + i, "volume": 10}
        for i in range(30)
    ]
    return pd.DataFrame(rows)


class WorkflowNodePreviewViewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="node-preview-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Node Preview Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Node Preview Test Graph")

    def _post(self, node, request_data=None):
        view = WorkflowNodePreviewView()
        view.request = type("Req", (), {"user": self.user, "data": request_data or {}})()
        with patch("workflows.viewsets.node_execution.get_recent_history", return_value=_stub_df()):
            return view.post(view.request, strategy_id=self.strategy.pk, node_client_id=node.client_id)

    def test_preview_matches_a_direct_executor_call_same_math_guaranteed(self):
        """El punto central del feature: el preview debe usar el MISMO
        NodeExecutor que un run real, no una reimplementación paralela."""
        ema_type = NodeDefinition.objects.get(pk="ema")
        node = WorkflowNode.objects.create(
            graph=self.graph, type=ema_type, client_id="node_ema_preview", config={"period": 5}
        )

        response = self._post(node)
        self.assertEqual(response.status_code, 200)

        df = _stub_df()
        direct_result = get_executor("ema").execute(node, ExecutionState(tick=None, df=df, run=None))
        self.assertEqual(response.data["output"], direct_result.output)

    def test_preview_leaves_zero_footprint_on_execution_history(self):
        """No NodeExecutionLog nuevo, y `graph.active_run_id` no cambia --
        la ausencia de huella es la mitad del contrato de esta vista."""
        ema_type = NodeDefinition.objects.get(pk="ema")
        node = WorkflowNode.objects.create(
            graph=self.graph, type=ema_type, client_id="node_ema_footprint", config={"period": 5}
        )
        log_count_before = NodeExecutionLog.objects.count()

        response = self._post(node)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(NodeExecutionLog.objects.count(), log_count_before)
        self.graph.refresh_from_db()
        self.assertIsNone(self.graph.active_run_id)

    def test_multi_timeframe_smc_node_does_not_crash(self):
        """Caso borde real: un nodo con su propio `config.timeframe` (distinto
        del tick) hace que `resolve_df()` necesite `state.run.graph`/
        `state.run.backtest_runs` -- confirma que el `WorkflowRun` desechable
        que crea la vista alcanza para resolverlo sin crashear."""
        swing_high_type = NodeDefinition.objects.get(pk="swing-high")
        node = WorkflowNode.objects.create(
            graph=self.graph, type=swing_high_type, client_id="node_swing_htf",
            config={"lookback": 5, "timeframe": "1d"},
        )

        # `resolve_df()` (`workflows/execution/nodes/_shared.py`) does a
        # LOCAL `from marketdata.services import get_history` inside its own
        # function body -- must patch the true source module, patching
        # `_shared.get_history` would have no effect on that local import.
        with patch("marketdata.services.get_history", return_value=_stub_df()):
            response = self._post(node)

        self.assertEqual(response.status_code, 200)

    def test_non_indicator_smc_node_is_rejected(self):
        """Un nodo de ejecución (ej. Market Order) nunca debe poder
        previsualizarse -- su executor SÍ puede tener efectos de lado
        (colocar una orden), a diferencia de indicadores/SMC."""
        market_order_type = NodeDefinition.objects.get(pk="market-order")
        node = WorkflowNode.objects.create(
            graph=self.graph, type=market_order_type, client_id="node_order_preview", config={}
        )

        response = self._post(node)

        self.assertEqual(response.status_code, 422)

    def test_node_not_found_returns_404(self):
        view = WorkflowNodePreviewView()
        view.request = type("Req", (), {"user": self.user, "data": {}})()
        response = view.post(view.request, strategy_id=self.strategy.pk, node_client_id="missing_node")
        self.assertEqual(response.status_code, 404)

    def test_no_recent_history_returns_422_without_crashing(self):
        ema_type = NodeDefinition.objects.get(pk="ema")
        node = WorkflowNode.objects.create(
            graph=self.graph, type=ema_type, client_id="node_ema_empty", config={"period": 5}
        )
        view = WorkflowNodePreviewView()
        view.request = type("Req", (), {"user": self.user, "data": {}})()
        with patch("workflows.viewsets.node_execution.get_recent_history", return_value=pd.DataFrame()):
            response = view.post(view.request, strategy_id=self.strategy.pk, node_client_id=node.client_id)
        self.assertEqual(response.status_code, 422)
