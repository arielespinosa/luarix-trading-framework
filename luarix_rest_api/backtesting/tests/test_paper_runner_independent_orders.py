"""Integración real de `PaperBacktestRunner._on_execution_report` con
`handle_execution_report` (workflows/execution/execution_report_bridge.py) --
`backtesting/tests.py` (el módulo por defecto de este app) es un stub de 3
líneas, cero cobertura, incluso para OCO -- este archivo es el primero.

No pasa por `PaperBacktestRunner.run()` completo (necesitaría velas reales
cacheadas + `compile_strategy`, fuera del alcance de esto) -- construye el
runner directo y ejercita `_on_execution_report` con reports reales de un
`PaperBroker` real, exactamente el método que de verdad traduce fills a
BacktestStats/TradeEvent Y (nuevo) a Trade/Order independientes."""

from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.brokers.paper import OrderSide, OrderStatus, OrderType, PaperBroker, PaperOrder
from app.core.models.orders import OrderRequest
from app.core.models.signals import Side
from app.rendering.stats import BacktestStats
from backtesting.execution.paper_runner import PaperBacktestRunner
from backtesting.models import BacktestRun, BacktestRunStatus, Trade as BacktestTrade
from brokers.models import Broker, BrokerAccount
from core.choices import TimeframeChoices
from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.context_ns import internal_ns
from workflows.execution.position_manager import create_pending_trade
from workflows.models import WorkflowGraph
from workflows.models.execution import WorkflowRun, WorkflowRunMode, WorkflowRunStatus
from workflows.models.trade import Trade, TradeStatus


def _candle(low, high, open_time=None):
    return SimpleNamespace(low=low, high=high, open_time=open_time or datetime(2024, 1, 1, tzinfo=dt_timezone.utc))


class PaperRunnerIndependentOrdersTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="paper-runner-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Paper Runner Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Paper Runner Test Graph")
        self.workflow_run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.BACKTEST,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )
        paper_broker_catalog, _ = Broker.objects.get_or_create(code="PAPER", defaults={"label": "Paper"})
        account, _ = BrokerAccount.objects.get_or_create(
            owner=self.user, broker=paper_broker_catalog, name="paper-runner-test-account",
        )
        self.backtest_run = BacktestRun.objects.create(
            owner=self.user, strategy=self.strategy, workflow_run=self.workflow_run, data_source_account=account,
            symbol=self.instrument, timeframe=TimeframeChoices.H4, initial_capital=1000.0,
            start_time=timezone.now(), status=BacktestRunStatus.RUNNING,
        )

        # Construye el runner SIN pasar por run() completo (necesitaría
        # velas reales + compile_strategy) -- solo lo que _on_execution_report
        # realmente usa. Enganchado exactamente igual que run() lo hace
        # (línea `self.broker.on_execution_report = self._on_execution_report`).
        self.runner = PaperBacktestRunner(self.backtest_run)
        self.runner.stats = BacktestStats(initial_capital=1000.0, symbol="BTCUSDT", start_time=timezone.now())
        self.runner.broker = PaperBroker()
        self.runner.broker.on_execution_report = self.runner._on_execution_report
        self.runner.workflow_run = self.workflow_run

    def _place_entry(self, side=Side.BUY, price=100.0) -> tuple[str, PaperOrder]:
        """Vía `broker.place_order()` real (no un PaperOrder armado a mano)
        -- dispara el evento "NEW" real por el callback ya enganchado,
        exactamente como pasaría en una corrida real."""
        ack, _ = self.runner.broker.place_order(
            OrderRequest(symbol="BTCUSDT", side=side, quantity=1.0, price=price)
        )
        order_id = ack.exchange_order_id
        order = next(o for o in self.runner.broker.state.pending_orders if str(o.order_id) == order_id)
        return order_id, order

    def _fill(self, order: PaperOrder, low, high) -> None:
        self.runner.broker._fill(order, _candle(low, high))


class OcoModeStillFeedsBacktestStatsTests(PaperRunnerIndependentOrdersTests):
    """Regresión: order_mode="oco" (default) -- BacktestStats se sigue
    llenando exactamente igual que antes de este trabajo, cero Trade
    (independiente) tocado."""

    def test_oco_fill_feeds_stats_and_touches_no_independent_trade(self):
        order_id, entry = self._place_entry()  # "NEW" ya disparó self.stats.on_signal vía el callback
        internal_ns(self.workflow_run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.workflow_run.context_data)["_pending_take_profit"] = 110.0

        self._fill(entry, low=99.0, high=101.0)  # dispara el "TRADE" real vía broker._emit -> callback

        self.assertIn(order_id, self.runner.stats.trades)
        self.assertEqual(Trade.objects.filter(workflow_run=self.workflow_run).count(), 0)
        self.assertEqual(len(self.runner.broker.state.oco_orders), 1)


class IndependentModeFeedsBacktestStatsAndTradeTests(PaperRunnerIndependentOrdersTests):
    """order_mode="independent" -- BacktestStats se llena IGUAL (mismo
    comportamiento visible en el dashboard de backtest), Y ADEMÁS queda un
    `Trade`/`Order` real (nuevo)."""

    def test_independent_entry_and_tp_fill_close_the_loop(self):
        order_id, entry = self._place_entry()
        trade = create_pending_trade(
            self.workflow_run, symbol="BTCUSDT", side="BUY", quantity=1.0, entry_price=100.0,
            entry_client_order_id=order_id, entry_exchange_order_id=order_id,
        )
        internal_ns(self.workflow_run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.workflow_run.context_data)["_pending_take_profit"] = 110.0
        internal_ns(self.workflow_run.context_data)["_pending_stop_loss_mode"] = "independent"
        internal_ns(self.workflow_run.context_data)["_pending_take_profit_mode"] = "independent"

        self._fill(entry, low=99.0, high=101.0)

        trade.refresh_from_db()
        self.assertEqual(trade.status, TradeStatus.ACTIVE)
        self.assertIn(order_id, self.runner.stats.trades)  # BacktestStats también se llenó
        self.assertEqual(len(self.runner.broker.state.oco_orders), 0)  # nunca se usó OCO

        tp_order_id = int(trade.tp_order.exchange_order_id)
        tp_paper_order = next(o for o in self.runner.broker.state.pending_orders if o.order_id == tp_order_id)
        self._fill(tp_paper_order, low=109.0, high=111.0)

        trade.refresh_from_db()
        self.assertEqual(trade.status, TradeStatus.CLOSED_TP)
        stats_rec = self.runner.stats.trades[order_id]
        self.assertEqual(stats_rec.exit_reason, "TP")  # BacktestStats también cerró el trade

    def test_backtesting_trade_model_untouched_by_independent_mode(self):
        """`backtesting.models.Trade` (el modelo LEGADO, poblado solo al
        final por `_persist_results`) no se toca en absoluto por este
        camino -- confirma que no hay escritura cruzada accidental."""
        order_id, entry = self._place_entry()
        create_pending_trade(
            self.workflow_run, symbol="BTCUSDT", side="BUY", quantity=1.0, entry_price=100.0,
            entry_client_order_id=order_id, entry_exchange_order_id=order_id,
        )
        internal_ns(self.workflow_run.context_data)["_pending_stop_loss"] = 95.0
        internal_ns(self.workflow_run.context_data)["_pending_take_profit"] = 110.0
        internal_ns(self.workflow_run.context_data)["_pending_stop_loss_mode"] = "independent"
        internal_ns(self.workflow_run.context_data)["_pending_take_profit_mode"] = "independent"

        self._fill(entry, low=99.0, high=101.0)

        self.assertEqual(BacktestTrade.objects.filter(backtest_run=self.backtest_run).count(), 0)
