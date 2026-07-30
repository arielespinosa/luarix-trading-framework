"""Stage 2 de "órdenes independientes" -- `PositionManager` (ver el plan de
Trade/PositionManager). `django.test.TestCase` con DB real: a diferencia de
los tests de ejecución de nodos (que evitan la BD con fakes), esto SÍ escribe
filas reales de `Trade`/`Order` -- es justamente lo que se está probando."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.core.models.orders import OrderAck
from app.core.models.orders import OrderStatus as CoreOrderStatus
from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.position_manager import (
    cancel_pending_trade,
    create_pending_trade,
    handle_exit_fill,
    open_independent_trade,
)
from workflows.models import WorkflowGraph
from workflows.models.execution import WorkflowRun, WorkflowRunMode, WorkflowRunStatus
from workflows.models.trade import Order, OrderRole, Trade, TradeStatus


class _FakeBroker:
    """Registra cancel_order() calls; place_order() devuelve un OrderAck
    fabricado con exchange_order_id incremental -- suficiente para ejercer
    PositionManager sin depender de PaperBroker."""

    def __init__(self):
        self.cancelled: list[str] = []
        self.cancelled_markets: list[str] = []
        self._next_id = 1000

    def place_order(self, order):
        self._next_id += 1
        ack = OrderAck(
            exchange_order_id=str(self._next_id), client_order_id=order.client_order_id,
            symbol=order.symbol, side=order.side, status=CoreOrderStatus.NEW,
        )
        return ack, []

    def cancel_order(self, symbol, order_id, market="spot"):
        # `market` es parte de la firma desde que `Broker.cancel_order` lo
        # acepta: en Bitunix spot y futuros son APIs distintas, y cancelar el
        # TP de una posición de futuros por la vía de spot no encuentra la
        # orden y devuelve un OK falso. Se registra para poder afirmarlo.
        self.cancelled.append(order_id)
        self.cancelled_markets.append(market)
        return OrderAck(exchange_order_id=order_id, symbol=symbol, status=CoreOrderStatus.CANCELED)


class PositionManagerTestCase(TestCase):
    def setUp(self):
        # get_or_create/get_user_model()-safe -- varias TestCase de este
        # archivo comparten `PositionManagerTestCase.setUp()`, y bajo el
        # pooler transaccional remoto (Supabase/PgBouncer) el rollback por
        # savepoint entre tests no siempre aísla filas de catálogo (`User`/
        # `Instrument`, unique real) tan limpio como con una BD local --
        # idempotente evita colisiones de "ya existe" sin depender de eso.
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="pm-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="PM Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="PM Test Graph")
        self.run = WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )
        self.broker = _FakeBroker()

    def _pending_trade(self) -> Trade:
        return create_pending_trade(
            self.run, symbol="BTCUSDT", side="BUY", quantity=1.0, entry_price=100.0,
            entry_client_order_id="tb-entry-1", entry_exchange_order_id="1001",
        )


class CreatePendingTradeTests(PositionManagerTestCase):
    def test_creates_trade_in_pending_with_entry_order(self):
        trade = self._pending_trade()
        self.assertEqual(trade.status, TradeStatus.PENDING)
        entry = trade.entry_order
        self.assertIsNotNone(entry)
        self.assertEqual(entry.role, OrderRole.ENTRY)
        self.assertEqual(entry.exchange_order_id, "1001")
        self.assertIsNone(trade.tp_order)
        self.assertIsNone(trade.sl_order)


class OpenIndependentTradeTests(PositionManagerTestCase):
    def test_places_tp_and_sl_and_activates_trade(self):
        trade = self._pending_trade()
        open_independent_trade(self.run, self.broker, trade, tp_price=110.0, sl_price=95.0)
        trade.refresh_from_db()

        self.assertEqual(trade.status, TradeStatus.ACTIVE)
        self.assertEqual(trade.tp_price, 110.0)
        self.assertEqual(trade.sl_price, 95.0)

        tp = trade.tp_order
        sl = trade.sl_order
        self.assertIsNotNone(tp)
        self.assertIsNotNone(sl)
        self.assertEqual(tp.side, "SELL")  # opuesto a la entrada BUY
        self.assertEqual(sl.side, "SELL")
        self.assertEqual(sl.stop_price, 95.0)
        self.assertNotEqual(tp.exchange_order_id, sl.exchange_order_id)


class HandleExitFillTests(PositionManagerTestCase):
    def _active_trade(self) -> Trade:
        trade = self._pending_trade()
        return open_independent_trade(self.run, self.broker, trade, tp_price=110.0, sl_price=95.0)

    def test_tp_fill_cancels_sl_sibling_and_closes_trade(self):
        trade = self._active_trade()
        tp_order_id = trade.tp_order.exchange_order_id
        sl_order_id = trade.sl_order.exchange_order_id

        result = handle_exit_fill(self.run, self.broker, tp_order_id)

        self.assertIsNotNone(result)
        self.assertEqual(result.status, TradeStatus.CLOSED_TP)
        self.assertEqual(result.exit_reason, "TP")
        self.assertEqual(result.exit_price, 110.0)
        self.assertAlmostEqual(result.pnl, 10.0)  # (110-100)*1
        self.assertIn(sl_order_id, self.broker.cancelled)

        sl = Order.objects.get(exchange_order_id=sl_order_id)
        self.assertEqual(sl.status, CoreOrderStatus.CANCELED.value)

    def test_sl_fill_cancels_tp_sibling_and_closes_trade(self):
        trade = self._active_trade()
        tp_order_id = trade.tp_order.exchange_order_id
        sl_order_id = trade.sl_order.exchange_order_id

        result = handle_exit_fill(self.run, self.broker, sl_order_id)

        self.assertEqual(result.status, TradeStatus.CLOSED_SL)
        self.assertEqual(result.exit_reason, "SL")
        self.assertEqual(result.exit_price, 95.0)
        self.assertAlmostEqual(result.pnl, -5.0)  # (95-100)*1
        self.assertIn(tp_order_id, self.broker.cancelled)

    def test_unknown_order_id_returns_none(self):
        self._active_trade()
        result = handle_exit_fill(self.run, self.broker, "not-a-real-order-id")
        self.assertIsNone(result)

    def test_already_closed_trade_is_not_reprocessed(self):
        trade = self._active_trade()
        tp_order_id = trade.tp_order.exchange_order_id
        sl_order_id = trade.sl_order.exchange_order_id

        handle_exit_fill(self.run, self.broker, tp_order_id)
        cancelled_count_after_first = len(self.broker.cancelled)
        # Un segundo reporte para la MISMA orden TP (ej. reentrega del broker)
        # no debe volver a cancelar ni a mutar el Trade ya cerrado.
        handle_exit_fill(self.run, self.broker, tp_order_id)
        self.assertEqual(len(self.broker.cancelled), cancelled_count_after_first)


class CancelPendingTradeTests(PositionManagerTestCase):
    def test_cancels_entry_order_and_marks_trade_cancelled(self):
        trade = self._pending_trade()
        cancel_pending_trade(self.run, self.broker, trade)
        trade.refresh_from_db()

        self.assertEqual(trade.status, TradeStatus.CANCELLED)
        self.assertIn("1001", self.broker.cancelled)
        entry = trade.entry_order
        self.assertEqual(entry.status, CoreOrderStatus.CANCELED.value)
