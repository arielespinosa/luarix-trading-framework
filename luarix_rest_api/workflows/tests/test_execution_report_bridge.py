"""Stage 2 de "órdenes independientes" -- `handle_execution_report`
(workflows/execution/execution_report_bridge.py), la función compartida
entre el camino en vivo (`dispatch.py`) y backtest (`paper_runner.py`).
`django.test.TestCase` con DB real (necesita `WorkflowRun`/`Trade`/`Order`
reales) y un `PaperBroker` REAL (no un fake) -- así los execution reports que
llegan a `handle_execution_report` tienen el shape EXACTO que
`ExecutionReportFactory` produce, en vez de un dict armado a mano que podría
divergir sutilmente del real."""

from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.brokers.paper import OrderSide, OrderStatus, OrderType, PaperBroker, PaperOrder
from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.context_ns import internal_ns
from workflows.execution.execution_report_bridge import handle_execution_report
from workflows.execution.position_manager import create_pending_trade
from workflows.models import WorkflowGraph
from workflows.models.execution import WorkflowRun, WorkflowRunMode, WorkflowRunStatus
from workflows.models.trade import OrderRole, Trade, TradeStatus


def _candle(low=0.0, high=999999.0, open_time=None):
    from types import SimpleNamespace
    return SimpleNamespace(low=low, high=high, open_time=open_time or datetime(2024, 1, 1, tzinfo=dt_timezone.utc))


class ExecutionReportBridgeTestCase(TestCase):
    def setUp(self):
        # get_or_create -- ver el comentario equivalente en
        # test_position_manager.py::PositionManagerTestCase.setUp().
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="erb-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="ERB Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="ERB Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )
        self.broker = PaperBroker()
        # Mismo patrón de wiring que dispatch.py (en vivo) y paper_runner.py
        # (backtest) -- prueba que la función funciona enganchada así, sin
        # necesitar PaperBacktestRunner para nada.
        self.broker.on_execution_report = lambda report: handle_execution_report(self.run, self.broker, report)

    def _place_entry(self, side=OrderSide.BUY, price=Decimal("100"), order_id=1) -> PaperOrder:
        order = PaperOrder(
            symbol="BTCUSDT", side=side, type=OrderType.LIMIT, quantity=Decimal("1"),
            price=price, order_id=order_id, status=OrderStatus.NEW,
        )
        self.broker.state.pending_orders.append(order)
        return order

    def _fill(self, order: PaperOrder, low=99.0, high=101.0) -> None:
        candle = _candle(low=low, high=high, open_time=datetime(2024, 1, 1, tzinfo=dt_timezone.utc))
        self.broker._fill(order, candle)


class OcoEntryFillUnchangedTests(ExecutionReportBridgeTestCase):
    """order_mode="oco" (default/sin setear) -- comportamiento IDÉNTICO al
    de antes de este trabajo: coloca el OCO real, ningún Trade tocado."""

    def test_default_mode_places_oco_and_touches_no_trade(self):
        entry = self._place_entry(order_id=1)
        internal_ns(self.run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.run.context_data)["_pending_take_profit"] = 110.0
        # order_mode deliberadamente NO seteado -- default "oco".

        self._fill(entry)

        self.assertEqual(len(self.broker.state.oco_orders), 1)
        self.assertEqual(Trade.objects.filter(workflow_run=self.run).count(), 0)

    def test_explicit_oco_mode_also_places_oco(self):
        entry = self._place_entry(order_id=2)
        internal_ns(self.run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.run.context_data)["_pending_take_profit"] = 110.0
        internal_ns(self.run.context_data)["_pending_stop_loss_mode"] = "oco"
        internal_ns(self.run.context_data)["_pending_take_profit_mode"] = "oco"

        self._fill(entry)

        self.assertEqual(len(self.broker.state.oco_orders), 1)
        self.assertEqual(Trade.objects.filter(workflow_run=self.run).count(), 0)


class IndependentEntryFillTests(ExecutionReportBridgeTestCase):
    def test_independent_mode_opens_trade_with_independent_tp_sl_orders(self):
        entry = self._place_entry(order_id=10)
        trade = create_pending_trade(
            self.run, symbol="BTCUSDT", side="BUY", quantity=1.0, entry_price=100.0,
            entry_client_order_id="10", entry_exchange_order_id="10",
        )
        internal_ns(self.run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.run.context_data)["_pending_take_profit"] = 110.0
        internal_ns(self.run.context_data)["_pending_stop_loss_mode"] = "independent"
        internal_ns(self.run.context_data)["_pending_take_profit_mode"] = "independent"

        self._fill(entry)

        trade.refresh_from_db()
        self.assertEqual(trade.status, TradeStatus.ACTIVE)
        self.assertEqual(len(self.broker.state.oco_orders), 0)  # nada de OCO en este modo
        tp = trade.tp_order
        sl = trade.sl_order
        self.assertIsNotNone(tp)
        self.assertIsNotNone(sl)
        pending_ids = {str(o.order_id) for o in self.broker.state.pending_orders}
        self.assertIn(tp.exchange_order_id, pending_ids)
        self.assertIn(sl.exchange_order_id, pending_ids)


class IndependentExitFillTests(ExecutionReportBridgeTestCase):
    def _open_trade(self) -> Trade:
        entry = self._place_entry(order_id=20)
        trade = create_pending_trade(
            self.run, symbol="BTCUSDT", side="BUY", quantity=1.0, entry_price=100.0,
            entry_client_order_id="20", entry_exchange_order_id="20",
        )
        internal_ns(self.run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.run.context_data)["_pending_take_profit"] = 110.0
        internal_ns(self.run.context_data)["_pending_stop_loss_mode"] = "independent"
        internal_ns(self.run.context_data)["_pending_take_profit_mode"] = "independent"
        self._fill(entry)
        trade.refresh_from_db()
        return trade

    def test_tp_fill_cancels_sl_and_closes_trade(self):
        trade = self._open_trade()
        tp_order_id = int(trade.tp_order.exchange_order_id)
        sl_order_id = trade.sl_order.exchange_order_id

        tp_paper_order = next(o for o in self.broker.state.pending_orders if o.order_id == tp_order_id)
        self._fill(tp_paper_order, low=109.0, high=111.0)

        trade.refresh_from_db()
        self.assertEqual(trade.status, TradeStatus.CLOSED_TP)
        self.assertEqual(trade.exit_reason, "TP")
        remaining_ids = {str(o.order_id) for o in self.broker.state.pending_orders}
        self.assertNotIn(sl_order_id, remaining_ids)

    def test_sl_fill_cancels_tp_and_closes_trade(self):
        trade = self._open_trade()
        sl_order_id = int(trade.sl_order.exchange_order_id)
        tp_order_id = trade.tp_order.exchange_order_id

        sl_paper_order = next(o for o in self.broker.state.pending_orders if o.order_id == sl_order_id)
        self._fill(sl_paper_order, low=94.0, high=96.0)

        trade.refresh_from_db()
        self.assertEqual(trade.status, TradeStatus.CLOSED_SL)
        self.assertEqual(trade.exit_reason, "SL")
        remaining_ids = {str(o.order_id) for o in self.broker.state.pending_orders}
        self.assertNotIn(tp_order_id, remaining_ids)


class TrancheIndependentModeTests(ExecutionReportBridgeTestCase):
    """Escenario real de la estrategia de Luis: 3 tramos, modo independiente
    -- el TP de UNO cancela las hermanas aún PENDING (sin llenar)."""

    def test_tp_of_one_tranche_cancels_still_pending_siblings(self):
        group_key = "100"
        entries = {
            "100": self._place_entry(order_id=100, price=Decimal("100")),
            "101": self._place_entry(order_id=101, price=Decimal("95")),
            "102": self._place_entry(order_id=102, price=Decimal("90")),
        }
        trades = {
            oid: create_pending_trade(
                self.run, symbol="BTCUSDT", side="BUY", quantity=1.0, entry_price=float(order.price),
                entry_client_order_id=oid, entry_exchange_order_id=oid, tranche_group_key=group_key,
            )
            for oid, order in entries.items()
        }
        internal_ns(self.run.context_data).setdefault("_tranche_groups", {})[group_key] = {
            "order_ids": ["100", "101", "102"], "sl": 85.0, "tp": 106.0, "order_mode": "independent",
        }

        # Solo la primera tranche (100) llena su entrada -- 101/102 quedan PENDING.
        self._fill(entries["100"])
        trades["100"].refresh_from_db()
        self.assertEqual(trades["100"].status, TradeStatus.ACTIVE)

        # Su TP llena -> cierra el Trade 100 Y cancela las entradas 101/102 aún pendientes.
        tp_order_id = int(trades["100"].tp_order.exchange_order_id)
        tp_paper_order = next(o for o in self.broker.state.pending_orders if o.order_id == tp_order_id)
        self._fill(tp_paper_order, low=105.0, high=107.0)

        trades["100"].refresh_from_db()
        self.assertEqual(trades["100"].status, TradeStatus.CLOSED_TP)
        remaining_ids = {str(o.order_id) for o in self.broker.state.pending_orders}
        self.assertNotIn("101", remaining_ids)
        self.assertNotIn("102", remaining_ids)
        self.assertNotIn(group_key, self.run.context_data.get("_internal", {}).get("_tranche_groups", {}))


class DispatchStyleWiringTests(ExecutionReportBridgeTestCase):
    """Confirma que `handle_execution_report` funciona enganchado de forma
    genérica (mismo patrón que `dispatch.py` usa en vivo) -- no depende de
    `PaperBacktestRunner` ni de ningún estado que solo exista en backtest."""

    def test_handle_execution_report_works_without_backtest_runner(self):
        entry = self._place_entry(order_id=200)
        internal_ns(self.run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.run.context_data)["_pending_take_profit"] = 110.0

        # Llamado directo (sin pasar por broker.on_execution_report en absoluto)
        # -- exactamente como lo haría un caller nuevo, ej. dispatch.py.
        from app.brokers.paper import ExecutionReportFactory
        entry.status = OrderStatus.FILLED
        entry.fill_price = Decimal("100")
        entry.transact_time = datetime(2024, 1, 1, tzinfo=dt_timezone.utc)
        report = ExecutionReportFactory.fill(entry)

        outcome = handle_execution_report(self.run, self.broker, report)

        self.assertEqual(outcome.kind, "entry_fill")
        self.assertEqual(outcome.order_mode, "oco")
