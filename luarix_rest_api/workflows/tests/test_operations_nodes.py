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

    def test_con_cache_provisto_la_segunda_llamada_no_vuelve_a_resolver(self):
        # El caché lo llena PaperBacktestRunner una sola vez por corrida (ver
        # ExecutionState.account_context_cache) -- sin él (`_state()` normal,
        # ver el resto de esta clase) el comportamiento es el de siempre,
        # resolver cada vez. Acá se prueba explícitamente que, CON caché, una
        # segunda resolución para el MISMO node.pk devuelve lo cacheado en
        # vez de recalcular -- se demuestra reconectando el nodo a un
        # sub-nodo con un `market` distinto entre llamadas y confirmando que
        # el segundo resultado sigue siendo el del primero.
        cache: dict[int, tuple] = {}
        state = ExecutionState(
            tick=None, df=None, run=FakeRun(), broker=None, node_outputs={},
            account_context_cache=cache,
        )
        node = FakeNode(pk=42, incoming_edges=[_paper_subnode_edge({"market": "spot"})])

        first_market = _account_context(node, state)[1]
        self.assertEqual(first_market, "spot")
        self.assertIn(42, cache)

        node.incoming_edges = FakeNode(incoming_edges=[_paper_subnode_edge({"market": "futures"})]).incoming_edges
        second_market = _account_context(node, state)[1]
        self.assertEqual(second_market, "spot", "debió devolver lo cacheado, no re-resolver contra el nuevo cableado")


class OpenOrdersSymbolTests(TestCase):
    """`symbol` opcional: vacio = el par de la estrategia, escrito = ese par.

    Las dos versiones anteriores fallaban en un extremo cada una -- 0065
    dejaba el par indefinido por defecto (y el spot de Bitunix exige uno),
    0067 lo fijaba a la estrategia sin escapatoria. Aqui se comprueban los
    dos casos a la vez."""

    def _state_con_pendientes(self, *orders):
        return _state(broker=_FakeBroker(EngineState(pending_orders=list(orders))))

    def _pending(self, symbol, order_id):
        return PaperOrder(
            symbol=symbol, side=OrderSide.BUY, type=OrderType.LIMIT, quantity=Decimal("1"),
            price=Decimal("100"), status=OrderStatus.NEW, order_id=order_id,
        )

    def test_vacio_cae_al_par_de_la_estrategia(self):
        node = FakeNode(incoming_edges=[_paper_subnode_edge()])
        result = OpenOrdersExecutor().execute(
            node, self._state_con_pendientes(self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)))
        self.assertEqual([o["symbol"] for o in result.output], ["BTCUSDT"])

    def test_un_symbol_escrito_acota_a_ese_par(self):
        # Lo que 0067 se habia llevado por delante: poder mirar OTRO par.
        node = FakeNode({"symbol": "BNBUSDT"}, incoming_edges=[_paper_subnode_edge()])
        result = OpenOrdersExecutor().execute(
            node, self._state_con_pendientes(self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)))
        self.assertEqual([o["symbol"] for o in result.output], ["BNBUSDT"])

    def test_se_normaliza_a_mayusculas_y_sin_espacios(self):
        # Un "  bnbusdt " tecleado en el panel no deberia ser la causa de un
        # 400 del exchange.
        node = FakeNode({"symbol": "  bnbusdt "}, incoming_edges=[_paper_subnode_edge()])
        result = OpenOrdersExecutor().execute(
            node, self._state_con_pendientes(self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)))
        self.assertEqual([o["symbol"] for o in result.output], ["BNBUSDT"])


class OpenPositionsSymbolTests(TestCase):
    def _state_con_posiciones(self, *entries):
        return _state(broker=_FakeBroker(EngineState(filled_orders=list(entries))))

    def test_vacio_cae_al_par_de_la_estrategia(self):
        state = self._state_con_posiciones(
            _filled_entry(order_id=1, symbol="BTCUSDT"), _filled_entry(order_id=2, symbol="BNBUSDT"))
        result = OpenPositionsExecutor().execute(FakeNode(), state)
        self.assertEqual([p["symbol"] for p in result.output], ["BTCUSDT"])

    def test_un_symbol_escrito_acota_a_ese_par(self):
        # Sin este filtro, "?tengo posicion abierta?" en BTCUSDT respondia que
        # si por una posicion en otro par que abrio otra rama del grafo.
        state = self._state_con_posiciones(
            _filled_entry(order_id=1, symbol="BTCUSDT"), _filled_entry(order_id=2, symbol="BNBUSDT"))
        result = OpenPositionsExecutor().execute(FakeNode({"symbol": "BNBUSDT"}), state)
        self.assertEqual([p["symbol"] for p in result.output], ["BNBUSDT"])


class CancelOrdersExecutorTests(TestCase):
    class _CancellingBroker(_FakeBroker):
        def __init__(self, state):
            super().__init__(state)
            self.canceladas = []

        def cancel_order(self, symbol, order_id, market="spot"):
            self.canceladas.append((symbol, order_id))

    def _pending(self, symbol, order_id):
        return PaperOrder(
            symbol=symbol, side=OrderSide.BUY, type=OrderType.LIMIT, quantity=Decimal("1"),
            price=Decimal("100"), status=OrderStatus.NEW, order_id=order_id,
        )

    def _state_disparado(self, broker):
        """Un nodo Cancel Orders con su sub-nodo `paperbroker` y una compuerta
        abierta cualquiera colgada del puerto `in`."""
        from workflows.execution.types import NodeExecutionResult
        node = FakeNode(incoming_edges=[
            _paper_subnode_edge(),
            FakeEdge(source_node_id=9, client_id="rsi", target_port="in", source_port="out", type_id="rsi"),
        ])
        state = _state(broker=broker)
        state.node_outputs[9] = NodeExecutionResult(output={"rsi": 70})
        state.executed_nodes[9] = type(
            "N", (), {"type_id": "rsi", "type": type("T", (), {"outputs": [{"id": "out"}]})()})()
        return node, state

    def test_sin_compuerta_no_cancela_nada(self):
        # Cancelar es una accion, no una consulta: sin nada truthy en la
        # entrada el nodo no debe tocar el broker.
        node = FakeNode(incoming_edges=[_paper_subnode_edge()])
        self.assertIsNone(CancelOrdersExecutor().execute(node, _state()).output)

    def test_vacio_cancela_solo_el_par_de_la_estrategia(self):
        broker = self._CancellingBroker(EngineState(
            pending_orders=[self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)]))
        node, state = self._state_disparado(broker)
        result = CancelOrdersExecutor().execute(node, state)
        self.assertEqual(broker.canceladas, [("BTCUSDT", 1)])
        self.assertEqual(result.output["symbol"], "BTCUSDT")

    def test_un_symbol_escrito_cancela_solo_ese_par(self):
        broker = self._CancellingBroker(EngineState(
            pending_orders=[self._pending("BTCUSDT", 1), self._pending("BNBUSDT", 2)]))
        node, state = self._state_disparado(broker)
        node.config["symbol"] = "BNBUSDT"
        result = CancelOrdersExecutor().execute(node, state)
        self.assertEqual(broker.canceladas, [("BNBUSDT", 2)])
        self.assertEqual(result.output["symbol"], "BNBUSDT")


class OrderSideAndSizeTests(TestCase):
    """`side` y `size_pct` en los nodos de orden -- antes ambos implicitos."""

    def test_side_explicito_gana(self):
        from workflows.execution.nodes._shared import resolve_order_side
        self.assertEqual(resolve_order_side(FakeNode({"side": "sell"}), _state()), "SELL")
        self.assertEqual(resolve_order_side(FakeNode({"side": "buy"}), _state()), "BUY")
        # Sinonimos del vocabulario de la estrategia.
        self.assertEqual(resolve_order_side(FakeNode({"side": "short"}), _state()), "SELL")
        self.assertEqual(resolve_order_side(FakeNode({"side": "long"}), _state()), "BUY")

    def test_auto_delega_en_la_deduccion_de_siempre(self):
        from workflows.execution.nodes._shared import resolve_order_side
        from workflows.tests._fakes import FakeGraph

        class FakeStrategy:
            side = "SELL"

        state = ExecutionState(tick=None, df=None, node_outputs={},
                               run=FakeRun(graph=FakeGraph(strategy=FakeStrategy())))
        # Sin `entry-condition` que haya disparado, cae al lado estatico de
        # la estrategia -- comportamiento previo, intacto.
        self.assertEqual(resolve_order_side(FakeNode(), state), "SELL")
        self.assertEqual(resolve_order_side(FakeNode({"side": "auto"}), state), "SELL")

    def test_size_pct_se_convierte_a_fraccion(self):
        from workflows.execution.nodes._shared import resolve_order_percent
        self.assertAlmostEqual(resolve_order_percent(FakeNode({"size_pct": 10})), 0.10)
        self.assertAlmostEqual(resolve_order_percent(FakeNode({"size_pct": "2.5"})), 0.025)

    def test_size_pct_por_defecto_conserva_el_99_de_antes(self):
        from workflows.execution.nodes._shared import resolve_order_percent
        self.assertAlmostEqual(resolve_order_percent(FakeNode()), 0.99)

    def test_size_pct_se_recorta_en_vez_de_reventar(self):
        # `calc_quantity` exige 0 < percent < 1 ESTRICTO: un 100 escrito a
        # mano haria fallar la orden por un tecnicismo del intervalo abierto.
        from workflows.execution.nodes._shared import resolve_order_percent
        self.assertAlmostEqual(resolve_order_percent(FakeNode({"size_pct": 100})), 0.99)
        self.assertAlmostEqual(resolve_order_percent(FakeNode({"size_pct": 0})), 0.99)
        self.assertAlmostEqual(resolve_order_percent(FakeNode({"size_pct": "basura"})), 0.99)


class _FakeType:
    """Un NodeDefinition minimo: solo `outputs`, que es lo que mira
    `gate_edge_is_open` para saber si el upstream es un gate de dos puertos."""

    def __init__(self, outputs):
        self.outputs = outputs


class _FakeGateNode:
    def __init__(self, type_id="if", outputs=None):
        self.type_id = type_id
        self.type = _FakeType(outputs or [{"id": "true"}, {"id": "false"}])


class GateBranchTests(TestCase):
    """Una arista que sale de un IF se juzga por su PUERTO, no por la
    truthiness del resultado.

    Sin esto, un nodo colgado del puerto `false` de un IF que da False
    quedaba en la rama abierta (el motor no lo poda, correctamente) pero
    `gate_triggered` leia ese False y no disparaba: la rama `false` no
    ejecutaba NADA, nunca. Con un limit-order ahi colgado, la orden no se
    colocaba jamas aunque el log dijera que el nodo corrio bien."""

    def _state_con_if(self, resultado):
        from workflows.execution.types import NodeExecutionResult
        state = _state()
        state.executed_nodes[1] = _FakeGateNode()
        state.node_outputs[1] = NodeExecutionResult(output={"result": resultado, "conditions": []})
        return state

    def _nodo_en_puerto(self, source_port):
        return FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="node_9", target_port="in",
                     source_port=source_port, type_id="if"),
        ])

    def test_puerto_false_dispara_cuando_el_if_da_false(self):
        from workflows.execution.nodes._shared import gate_triggered
        self.assertTrue(gate_triggered(self._nodo_en_puerto("false"), self._state_con_if(False)))

    def test_puerto_false_no_dispara_cuando_el_if_da_true(self):
        from workflows.execution.nodes._shared import gate_triggered
        self.assertFalse(gate_triggered(self._nodo_en_puerto("false"), self._state_con_if(True)))

    def test_puerto_true_dispara_cuando_el_if_da_true(self):
        from workflows.execution.nodes._shared import gate_triggered
        self.assertTrue(gate_triggered(self._nodo_en_puerto("true"), self._state_con_if(True)))

    def test_puerto_true_no_dispara_cuando_el_if_da_false(self):
        from workflows.execution.nodes._shared import gate_triggered
        self.assertFalse(gate_triggered(self._nodo_en_puerto("true"), self._state_con_if(False)))

    def test_upstream_triggered_sigue_el_mismo_criterio(self):
        from workflows.execution.nodes._shared import _upstream_triggered
        self.assertTrue(_upstream_triggered(self._nodo_en_puerto("false"), self._state_con_if(False)))
        self.assertFalse(_upstream_triggered(self._nodo_en_puerto("true"), self._state_con_if(False)))

    def test_un_upstream_normal_sigue_juzgandose_por_truthiness(self):
        # Solo las aristas que salen de un gate de dos puertos cambian de
        # criterio; el resto del grafo no se entera.
        from workflows.execution.nodes._shared import gate_triggered
        from workflows.execution.types import NodeExecutionResult
        state = _state()
        state.executed_nodes[1] = _FakeGateNode(type_id="rsi", outputs=[{"id": "out"}])
        state.node_outputs[1] = NodeExecutionResult(output={"rsi": 71.0})
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="rsi", target_port="in", source_port="out", type_id="rsi"),
        ])
        self.assertTrue(gate_triggered(node, state))


class OrderMarketRoutingTests(TestCase):
    """La orden viaja con el mercado del sub-nodo Broker.

    Antes `OrderRequest` no tenia el campo y TODO se colocaba en spot,
    incluso con el grafo configurado en futuros: el selector solo llegaba a
    las consultas de cuenta, no a la colocacion."""

    class _RecordingBroker:
        def __init__(self):
            self.recibida = None

        def get_balance(self, market="spot"):
            return {}

        def place_order(self, order):
            self.recibida = order
            class _Ack:
                exchange_order_id = "42"
            return _Ack(), []

    def _state_con_estrategia(self, broker):
        from workflows.tests._fakes import FakeGraph

        class FakeStrategy:
            side = "BUY"
            capital = 10000.0
            symbol_id = "BTCUSDT"

        class FakeTick:
            close = 63000.0

        return ExecutionState(tick=FakeTick(), df=None, node_outputs={}, broker=broker,
                              run=FakeRun(graph=FakeGraph(strategy=FakeStrategy())))

    def _nodo(self, market, config=None):
        edge = FakeEdge(source_node_id=1, client_id="broker", target_port="broker",
                        type_id="paperbroker", node_kind="subnode", config={"market": market})
        return FakeNode(config=config, incoming_edges=[edge])

    def test_limit_order_hereda_futuros(self):
        from workflows.execution.nodes.execution import LimitOrderExecutor
        from workflows.execution.types import NodeExecutionResult
        broker = self._RecordingBroker()
        state = self._state_con_estrategia(broker)
        node = self._nodo("futures", {"side": "buy", "price": "50000", "size_pct": 1})
        # Una compuerta abierta cualquiera para que dispare.
        state.executed_nodes[9] = type("N", (), {"type_id": "rsi", "type": type("T", (), {"outputs": [{"id": "out"}]})()})()
        state.node_outputs[9] = NodeExecutionResult(output={"rsi": 70})
        node.incoming_edges._edges.append(
            FakeEdge(source_node_id=9, client_id="rsi", target_port="in", source_port="out", type_id="rsi"))

        result = LimitOrderExecutor().execute(node, state)
        self.assertEqual(broker.recibida.market, "futures")
        self.assertEqual(broker.recibida.side.value, "BUY")
        self.assertEqual(broker.recibida.price, 50000.0)
        # 1% de los 10.000 de capital de la estrategia, a 50.000 -> 0.002
        self.assertAlmostEqual(broker.recibida.quantity, 0.002)
        self.assertEqual(result.output["market"], "futures")

    def test_spot_por_defecto(self):
        from app.core.models.orders import OrderRequest
        from app.core.models.signals import Side
        # Cualquier llamador que no pase `market` sigue yendo a spot.
        o = OrderRequest(symbol="BTCUSDT", side=Side.BUY, quantity=1.0)
        self.assertEqual(o.market, "spot")


class ExecutionBrokerRoutingTests(TestCase):
    """A DONDE va la orden. Antes iba SIEMPRE a `state.broker` (el
    simulador), dijera lo que dijera el sub-nodo Broker: el sintoma era un
    `exchange_order_id: "1"` -- el contador del PaperBroker -- en un log que
    por lo demas parecia correcto."""

    class _Simulador:
        def get_balance(self, market="spot"):
            return {}

    class _Real:
        def get_balance(self, market="spot"):
            return {}

    def _state(self, run_mode="manual", broker=None):
        from workflows.tests._fakes import FakeGraph
        run = FakeRun(graph=FakeGraph())
        run.run_mode = run_mode
        return ExecutionState(tick=None, df=None, node_outputs={}, broker=broker, run=run)

    def test_backtest_nunca_sale_al_exchange(self):
        # Innegociable: un grafo de backtest tiene una cuenta real cableada
        # (es de donde saca las velas). Sin esta guarda, correr el backtest
        # dispararia ordenes reales por cada vela del historico.
        from workflows.execution.nodes.execution import _execution_broker
        simulador = self._Simulador()
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="broker", target_port="broker",
                     type_id="bitunix", node_kind="subnode", config={"market": "futures"}),
        ])
        broker, market = _execution_broker(node, self._state("backtest", simulador))
        self.assertIs(broker, simulador)
        self.assertEqual(market, "spot")

    def test_con_paperbroker_va_al_simulador(self):
        from workflows.execution.nodes.execution import _execution_broker
        simulador = self._Simulador()
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="broker", target_port="broker",
                     type_id="paperbroker", node_kind="subnode", config={"market": "futures"}),
        ])
        broker, market = _execution_broker(node, self._state("manual", simulador))
        self.assertIs(broker, simulador)
        self.assertEqual(market, "futures")

    def test_sin_subnodo_va_al_simulador(self):
        from workflows.execution.nodes.execution import _execution_broker
        simulador = self._Simulador()
        broker, _ = _execution_broker(FakeNode(), self._state("manual", simulador))
        self.assertIs(broker, simulador)


class RealBrokerSwitchTests(TestCase):
    """El interruptor "Use real broker". Apagado (por defecto) TODO va al
    simulador, aunque el grafo tenga una cuenta real cableada."""

    class _Simulador:
        def get_balance(self, market="spot"):
            return {"USDT": 10000.0}

    def _nodo_con_bitunix(self):
        return FakeNode(incoming_edges=[
            FakeEdge(source_node_id=1, client_id="broker", target_port="broker",
                     type_id="bitunix", node_kind="subnode", config={"market": "futures"}),
        ])

    def _state(self, allow_real):
        from workflows.tests._fakes import FakeGraph
        return ExecutionState(tick=None, df=None, node_outputs={}, broker=self._Simulador(),
                              run=FakeRun(graph=FakeGraph()), allow_real_broker=allow_real)

    def test_apagado_va_al_simulador_pese_al_subnodo_real(self):
        source, market, broker = _account_context(self._nodo_con_bitunix(), self._state(False))
        self.assertEqual(source, "paper")
        # El mercado SI se hereda igual: apagar el interruptor no convierte
        # una estrategia de futuros en una de spot, solo la simula.
        self.assertEqual(market, "futures")
        self.assertIsInstance(broker, self._Simulador)

    def test_por_defecto_esta_apagado(self):
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})
        self.assertFalse(state.allow_real_broker)

    def test_el_balance_apagado_es_el_simulado(self):
        result = BalanceExecutor().execute(self._nodo_con_bitunix(), self._state(False))
        self.assertEqual(result.output, [{"asset": "USDT", "amount": 10000.0, "source": "paper"}])
