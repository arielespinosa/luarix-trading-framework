"""OpenPositionsExecutor / OpenOrdersExecutor -- leen `state.broker.state`
(EngineState real de app.brokers.paper) directo, sin depender de
`operations_snapshot.sync_operations_snapshot` (que en live solo corre al
final del pase y en backtest no corre nunca)."""

from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase

from app.brokers.paper import EngineState, OrderSide, OrderStatus, OrderType, PaperOCO, PaperOrder
from workflows.execution.nodes.execution import (
    BalanceExecutor,
    CancelOrdersExecutor,
    OpenOrdersExecutor,
    OpenPositionsExecutor,
    _account_context,
)
from workflows.execution.types import ExecutionState
from workflows.tests._fakes import FakeEdge, FakeNode, FakeRun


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


class _FakeBalanceBroker:
    """Solo lo que `BalanceExecutor` le pide a un broker: `get_balance()`.
    Suficiente para el camino `paperbroker` (que lee `state.broker`) sin
    tocar ninguna API real."""

    def __init__(self, balances):
        self._balances = balances
        self.market_pedido = None

    def get_balance(self, market="spot"):
        self.market_pedido = market
        return self._balances


def _node_with_paper_broker(config=None):
    """Un nodo Balance con un sub-nodo `paperbroker` colgado de su slot
    `broker` -- el camino que NO necesita `BrokerAccount` ni ORM."""
    edge = FakeEdge(source_node_id=1, client_id="broker", target_port="broker",
                    type_id="paperbroker", node_kind="subnode")
    return FakeNode(config=config, incoming_edges=[edge])


class BalanceExecutorTests(TestCase):
    def test_paperbroker_subnode_reads_the_run_broker(self):
        node = _node_with_paper_broker()
        result = BalanceExecutor().execute(node, _state(broker=_FakeBalanceBroker({"USDT": 10000.0})))
        self.assertEqual(result.output, [{"asset": "USDT", "amount": 10000.0, "source": "paper"}])

    def test_zero_balances_hidden_by_default(self):
        node = _node_with_paper_broker()
        broker = _FakeBalanceBroker({"USDT": 500.0, "DOGE": 0.0, "BTC": 0.0})
        self.assertEqual([r["asset"] for r in BalanceExecutor().execute(node, _state(broker=broker)).output], ["USDT"])

    def test_include_zero_keeps_them(self):
        node = _node_with_paper_broker({"include_zero": True})
        broker = _FakeBalanceBroker({"USDT": 500.0, "DOGE": 0.0})
        self.assertEqual(len(BalanceExecutor().execute(node, _state(broker=broker)).output), 2)

    def test_sorted_by_amount_descending(self):
        node = _node_with_paper_broker()
        broker = _FakeBalanceBroker({"BNB": 5.0, "USDT": 900.0, "BTC": 120.0})
        result = BalanceExecutor().execute(node, _state(broker=broker))
        self.assertEqual([r["asset"] for r in result.output], ["USDT", "BTC", "BNB"])

    def test_asset_filter_is_case_insensitive_and_leaves_one_record(self):
        # Un solo registro es lo que hace predecible
        # `{{ $node["balance"].json.amount }}`: sobre una lista, el resolutor
        # de expresiones devuelve el ULTIMO elemento.
        node = _node_with_paper_broker({"asset": " usdt "})
        broker = _FakeBalanceBroker({"USDT": 900.0, "BTC": 120.0})
        result = BalanceExecutor().execute(node, _state(broker=broker))
        self.assertEqual(result.output, [{"asset": "USDT", "amount": 900.0, "source": "paper"}])

    def test_no_broker_at_all_returns_empty_list(self):
        node = _node_with_paper_broker()
        self.assertEqual(BalanceExecutor().execute(node, _state(broker=None)).output, [])

    def test_asset_filter_emits_the_record_even_with_no_balance(self):
        # Clave para poder escribir `{{ ... .json.amount }} > X` en un IF: si
        # el registro pudiera desaparecer, el token no resolveria y la
        # comparacion fallaria en silencio en vez de dar False.
        node = _node_with_paper_broker({"asset": "USDT"})
        broker = _FakeBalanceBroker({"BTC": 3.0})
        result = BalanceExecutor().execute(node, _state(broker=broker))
        self.assertEqual(result.output, [{"asset": "USDT", "amount": 0.0, "source": "paper"}])


def _paper_subnode_edge(config=None):
    return FakeEdge(source_node_id=1, client_id="broker", target_port="broker",
                    type_id="paperbroker", node_kind="subnode", config=config)


class AccountContextTests(TestCase):
    """`_account_context` -- el resolutor que comparten Balance, Open Orders
    y Cancel Orders."""

    def test_el_market_sale_del_subnodo_de_conexion(self):
        # Es el punto de todo el diseño: spot/futuros NO es un parametro de
        # estos nodos, se hereda del sub-nodo Broker. Se usa un `paperbroker`
        # porque un `bitunix` obligaria a resolver una BrokerAccount real
        # contra la base; lo que se comprueba aqui es el cableado del valor.
        node = FakeNode(incoming_edges=[_paper_subnode_edge({"market": "futures"})])
        _source, market, _broker = _account_context(node, _state())
        self.assertEqual(market, "futures")

    def test_sin_market_configurado_cae_a_spot(self):
        node = FakeNode(incoming_edges=[_paper_subnode_edge()])
        self.assertEqual(_account_context(node, _state())[1], "spot")

    def test_el_market_llega_hasta_el_broker(self):
        node = FakeNode(incoming_edges=[_paper_subnode_edge({"market": "futures"})])
        broker = _FakeBalanceBroker({"USDT": 5.0})
        BalanceExecutor().execute(node, _state(broker=broker))
        self.assertEqual(broker.market_pedido, "futures")


class OpenOrdersSymbolFilterTests(TestCase):
    def _state_con_pendientes(self, *orders):
        return _state(broker=_FakeBroker(EngineState(pending_orders=list(orders))))

    def _pending(self, symbol, order_id):
        return PaperOrder(
            symbol=symbol, side=OrderSide.BUY, type=OrderType.LIMIT, quantity=Decimal("1"),
            price=Decimal("100"), status=OrderStatus.NEW, order_id=order_id,
        )

    def test_sin_symbol_devuelve_todos_los_pares(self):
        node = FakeNode(incoming_edges=[_paper_subnode_edge()])
        result = OpenOrdersExecutor().execute(
            node, self._state_con_pendientes(self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)))
        self.assertEqual({o["symbol"] for o in result.output}, {"BTCUSDT", "BNBUSDT"})

    def test_con_symbol_acota(self):
        node = FakeNode({"symbol": "bnbusdt"}, incoming_edges=[_paper_subnode_edge()])
        result = OpenOrdersExecutor().execute(
            node, self._state_con_pendientes(self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)))
        self.assertEqual([o["symbol"] for o in result.output], ["BNBUSDT"])


class CancelOrdersExecutorTests(TestCase):
    def test_sin_compuerta_no_cancela_nada(self):
        # Cancelar es una accion, no una consulta: sin nada truthy en la
        # entrada el nodo no debe tocar el broker.
        node = FakeNode(incoming_edges=[_paper_subnode_edge()])
        self.assertIsNone(CancelOrdersExecutor().execute(node, _state()).output)
