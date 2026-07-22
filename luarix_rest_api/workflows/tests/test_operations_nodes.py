"""OpenPositionsExecutor / OpenOrdersExecutor -- leen `state.broker.state`
(EngineState real de app.brokers.paper) directo, sin depender de
`operations_snapshot.sync_operations_snapshot` (que en live solo corre al
final del pase y en backtest no corre nunca)."""

from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase

from app.brokers.paper import EngineState, OrderSide, OrderStatus, OrderType, PaperOCO, PaperOrder
from workflows.execution.nodes.execution import OpenOrdersExecutor, OpenPositionsExecutor
from workflows.execution.types import ExecutionState
from workflows.tests._fakes import FakeNode, FakeRun


class _FakeBroker:
    def __init__(self, state: EngineState):
        self.state = state


def _state(broker=None) -> ExecutionState:
    return ExecutionState(tick=None, df=None, run=FakeRun(), broker=broker, node_outputs={})


def _filled_entry(order_id=1, symbol="BTCUSDT", side=OrderSide.BUY):
    return PaperOrder(
        symbol=symbol, side=side, type=OrderType.MARKET, quantity=Decimal("1"),
        order_id=order_id, status=OrderStatus.FILLED, fill_price=Decimal("100"),
        transact_time=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )


def _oco(list_id=1, symbol="BTCUSDT", active=True):
    tp = PaperOrder(
        symbol=symbol, side=OrderSide.SELL, type=OrderType.TAKE_PROFIT, quantity=Decimal("1"),
        price=Decimal("110"), order_list_id=list_id, is_oco_leg=True,
    )
    sl = PaperOrder(
        symbol=symbol, side=OrderSide.SELL, type=OrderType.STOP_LOSS, quantity=Decimal("1"),
        stop_price=Decimal("90"), order_list_id=list_id, is_oco_leg=True,
    )
    return PaperOCO(
        list_id=list_id, symbol=symbol, tp_order=tp, sl_order=sl, active=active,
        created_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )


class OpenPositionsExecutorTests(TestCase):
    def test_no_broker_returns_empty_list(self):
        result = OpenPositionsExecutor().execute(FakeNode(), _state(broker=None))
        self.assertEqual(result.output, [])

    def test_filled_entry_with_active_oco_is_open_position(self):
        engine_state = EngineState(filled_orders=[_filled_entry()], oco_orders=[_oco(active=True)])
        result = OpenPositionsExecutor().execute(FakeNode(), _state(broker=_FakeBroker(engine_state)))
        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["symbol"], "BTCUSDT")
        self.assertEqual(result.output[0]["direction"], "LONG")
        self.assertEqual(result.output[0]["tp_price"], 110.0)

    def test_closed_position_with_inactive_oco_is_excluded(self):
        engine_state = EngineState(filled_orders=[_filled_entry()], oco_orders=[_oco(active=False)])
        result = OpenPositionsExecutor().execute(FakeNode(), _state(broker=_FakeBroker(engine_state)))
        self.assertEqual(result.output, [])

    def test_entry_without_oco_is_still_an_open_position(self):
        engine_state = EngineState(filled_orders=[_filled_entry()])
        result = OpenPositionsExecutor().execute(FakeNode(), _state(broker=_FakeBroker(engine_state)))
        self.assertEqual(len(result.output), 1)
        self.assertIsNone(result.output[0]["tp_price"])


class OpenOrdersExecutorTests(TestCase):
    def test_no_broker_returns_empty_list(self):
        result = OpenOrdersExecutor().execute(FakeNode(), _state(broker=None))
        self.assertEqual(result.output, [])

    def test_pending_non_oco_leg_order_is_included(self):
        pending = PaperOrder(
            symbol="BTCUSDT", side=OrderSide.BUY, type=OrderType.LIMIT, quantity=Decimal("1"),
            price=Decimal("100"), status=OrderStatus.NEW, order_id=5,
        )
        engine_state = EngineState(pending_orders=[pending])
        result = OpenOrdersExecutor().execute(FakeNode(), _state(broker=_FakeBroker(engine_state)))
        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["order_id"], 5)
        self.assertEqual(result.output[0]["status"], "NEW")

    def test_oco_leg_pending_order_is_excluded(self):
        leg = PaperOrder(
            symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.TAKE_PROFIT, quantity=Decimal("1"),
            price=Decimal("110"), status=OrderStatus.NEW, is_oco_leg=True,
        )
        engine_state = EngineState(pending_orders=[leg])
        result = OpenOrdersExecutor().execute(FakeNode(), _state(broker=_FakeBroker(engine_state)))
        self.assertEqual(result.output, [])
