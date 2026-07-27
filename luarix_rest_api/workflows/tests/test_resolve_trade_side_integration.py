"""Integración real (motor + PaperBroker) de `resolve_trade_side` -- a
diferencia de `test_shared.py` (fakes aislados), esto corre
`MarketOrderExecutor` DENTRO de una pasada real de `WorkflowEngine.execute()`
sobre un grafo persistido de verdad, probando que la orden colocada por el
broker sale con el lado que dice el `entry-condition` real que disparó, no
`Strategy.side` estático -- exactamente el escenario que el plan de
backtesting genérico pedía verificar (ver también
`workflows/execution/nodes/execution.py::MarketOrderExecutor`)."""

from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.brokers.paper import PaperBroker
from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.engine import WorkflowEngine
from workflows.models import WorkflowGraph
from workflows.models.catalog import NodeDefinition
from workflows.models.execution import WorkflowRun, WorkflowRunMode, WorkflowRunStatus


class ResolveTradeSideEngineIntegrationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(
            username="resolve-side-engine-test-user", defaults={"password": "x"}
        )
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        # side="SELL" a propósito -- si una prueba de abajo espera BUY, esa
        # respuesta SOLO puede venir de `resolve_trade_side` leyendo el
        # `entry-condition` real, nunca de este fallback estático.
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Resolve Side Engine Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(), side="SELL",
        )
        self.on_start_type = NodeDefinition.objects.get(pk="on-start")
        self.entry_condition_type = NodeDefinition.objects.get(pk="entry-condition")
        self.market_order_type = NodeDefinition.objects.get(pk="market-order")

    def _build_graph(self, entry_side: str):
        graph = WorkflowGraph.objects.create(strategy=self.strategy, name=f"Graph {entry_side}")
        on_start = graph.nodes.create(client_id="start", type=self.on_start_type)
        entry = graph.nodes.create(
            client_id="entry", type=self.entry_condition_type, config={"side": entry_side, "logic": "or"},
        )
        market_order = graph.nodes.create(client_id="order", type=self.market_order_type)
        graph.edges.create(client_id="e1", source_node=on_start, target_node=entry, source_port="out", target_port="a")
        graph.edges.create(client_id="e2", source_node=entry, target_node=market_order, source_port="out", target_port="in")
        return graph, on_start, market_order

    def _run_and_get_order_side(self, entry_side: str) -> str:
        graph, on_start, market_order = self._build_graph(entry_side)
        run = WorkflowRun.objects.create(
            graph=graph, run_mode=WorkflowRunMode.MANUAL, status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )
        broker = PaperBroker()
        tick = SimpleNamespace(close=100.0, open_time=datetime(2024, 1, 1, tzinfo=dt_timezone.utc))
        state = WorkflowEngine(graph).execute(
            run, trigger_node=on_start, tick=tick, df=None, broker=broker, mode="cascade"
        )
        return state.node_outputs[market_order.pk].output["side"]

    def test_long_entry_condition_places_buy_despite_static_sell_side(self):
        self.assertEqual(self._run_and_get_order_side("long"), "BUY")

    def test_short_entry_condition_places_sell_despite_static_sell_side_too(self):
        # Mismo `Strategy.side="SELL"` que el caso "long" -- acá coincidiría
        # con el fallback por casualidad, así que además se prueba con el
        # fallback puesto en BUY (lo opuesto) para que "SELL" solo pueda
        # salir de `resolve_trade_side`.
        self.strategy.side = "BUY"
        self.strategy.save()
        self.assertEqual(self._run_and_get_order_side("short"), "SELL")
