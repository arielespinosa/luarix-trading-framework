"""El tracker de órdenes: cómo se entera el backend de un fill REAL.

Sin esto, una orden colocada en Bitunix/Binance se quedaba sin vigilancia en
cuanto terminaba la pasada del grafo -- `handle_execution_report` (que coloca
el TP/SL al llenar la entrada, y cancela la hermana al llenar una salida) solo
se disparaba desde `broker.on_execution_report`, y ese callback únicamente
existía enganchado al `PaperBroker`.
"""

from unittest import TestCase
from unittest.mock import patch

from app.core.models.orders import OrderStatus
from workflows.execution import order_tracker
from workflows.execution.exit_levels import resolve_exit_pair


class _FakeTrade:
    def __init__(self, market="spot"):
        self.metadata = {"market": market}
        self.pk = 1


class _FakeOrder:
    def __init__(self, role="entry", order_id="777", symbol="BTCUSDT", side="BUY",
                 order_type="LIMIT", quantity=0.002, price=60000.0, stop_price=None, market="spot"):
        self.role = role
        self.exchange_order_id = order_id
        self.symbol = symbol
        self.side = side
        self.order_type = order_type
        self.quantity = quantity
        self.price = price
        self.stop_price = stop_price
        self.fill_price = None
        self.trade = _FakeTrade(market)


class SyntheticReportTests(TestCase):
    """El report sintético tiene que hablar el MISMO idioma que el del
    PaperBroker, porque los dos entran por `handle_execution_report`."""

    def test_shape_compatible_con_el_bridge(self):
        report = order_tracker._synthetic_fill_report(_FakeOrder(), 60000.0)
        # Las claves exactas que `handle_execution_report` lee.
        for clave in ("x", "i", "g", "s", "S", "L", "z", "T"):
            self.assertIn(clave, report)
        self.assertEqual(report["x"], "TRADE")
        self.assertEqual(report["s"], "BTCUSDT")
        self.assertEqual(report["S"], "BUY")
        self.assertEqual(report["L"], 60000.0)

    def test_g_es_menos_uno_para_que_no_se_lea_como_oco(self):
        # `handle_execution_report` interpreta `g` distinto de -1 como "esto
        # es la pierna de un OCO nativo" y se va por otro camino. Las órdenes
        # que vigila el tracker son las que colocó el backend una a una.
        self.assertEqual(order_tracker._synthetic_fill_report(_FakeOrder(), 1.0)["g"], -1)

    def test_precio_de_un_stop_sale_del_stop_price(self):
        sl = _FakeOrder(role="stop_loss", order_type="STOP_LOSS_LIMIT", price=None, stop_price=59400.0)
        self.assertAlmostEqual(order_tracker._expected_fill_price(sl), 59400.0)

    def test_precio_de_un_limit_sale_del_price(self):
        self.assertAlmostEqual(order_tracker._expected_fill_price(_FakeOrder()), 60000.0)


class ReconcileOrderTests(TestCase):
    class _Broker:
        def __init__(self, status, boom=False):
            self._status = status
            self.boom = boom
            self.consultas = []

        def get_order_status(self, symbol, order_id, market="spot"):
            self.consultas.append((symbol, order_id, market))
            if self.boom:
                raise RuntimeError("la red se cayó")
            return self._status

    def test_una_orden_viva_no_dispara_nada(self):
        broker = self._Broker(OrderStatus.NEW)
        with patch.object(order_tracker, "handle_execution_report") as bridge:
            self.assertIsNone(order_tracker._reconcile_order(None, broker, _FakeOrder()))
            bridge.assert_not_called()

    def test_una_consulta_fallida_no_se_toma_por_un_fill(self):
        # Lo importante del caso: dar por llenada una orden por un error de
        # red colocaría un TP/SL contra una posición que no existe.
        broker = self._Broker(OrderStatus.NEW, boom=True)
        with patch.object(order_tracker, "handle_execution_report") as bridge:
            self.assertIsNone(order_tracker._reconcile_order(None, broker, _FakeOrder()))
            bridge.assert_not_called()

    def test_un_fill_pasa_por_el_bridge(self):
        broker = self._Broker(OrderStatus.FILLED)
        with patch.object(order_tracker, "handle_execution_report") as bridge:
            bridge.return_value = type("O", (), {"kind": "entry_fill"})()
            resultado = order_tracker._reconcile_order(None, broker, _FakeOrder())
        self.assertIn("llenó", resultado)
        bridge.assert_called_once()
        report = bridge.call_args[0][2]
        self.assertEqual(report["i"], "777")

    def test_el_market_del_trade_llega_a_la_consulta(self):
        # En Bitunix spot y futuros son APIs distintas: preguntar por una orden
        # de futuros en el endpoint de spot no la encuentra.
        broker = self._Broker(OrderStatus.NEW)
        order_tracker._reconcile_order(None, broker, _FakeOrder(market="futures"))
        self.assertEqual(broker.consultas[0][2], "futures")


class OcoDowngradeTests(TestCase):
    """`order_mode="oco"` contra un broker sin OCO nativo."""

    class _SinOco:
        supports_oco = False

    class _ConOco:
        supports_oco = True

    def test_se_degrada_a_independiente(self):
        # Antes de esto, un "oco" contra Bitunix reventaba con
        # NotImplementedError DENTRO del manejo del fill -- o sea con la
        # posición ya abierta y sin ninguna protección.
        from workflows.execution.execution_report_bridge import _downgrade_if_no_oco
        self.assertEqual(_downgrade_if_no_oco("oco", self._SinOco()), "independent")

    def test_con_oco_nativo_se_respeta(self):
        from workflows.execution.execution_report_bridge import _downgrade_if_no_oco
        self.assertEqual(_downgrade_if_no_oco("oco", self._ConOco()), "oco")

    def test_independiente_explicito_nunca_se_toca(self):
        from workflows.execution.execution_report_bridge import _downgrade_if_no_oco
        self.assertEqual(_downgrade_if_no_oco("independent", self._ConOco()), "independent")
        self.assertEqual(_downgrade_if_no_oco("independent", self._SinOco()), "independent")

    def test_sin_broker_no_adivina(self):
        # `_resolve_order_mode` se sigue pudiendo llamar sin broker (backtest,
        # tests viejos) y ahí no hay capacidad que consultar.
        from workflows.execution.execution_report_bridge import _downgrade_if_no_oco
        self.assertEqual(_downgrade_if_no_oco("oco", None), "oco")


class EndToEndLevelsTests(TestCase):
    """El caso que el usuario quiere probar, de punta a punta pero sin red:
    límite en 60.000, TP 6%, SL 2%."""

    def test_limite_60000_tp_6_sl_2(self):
        sl, tp = resolve_exit_pair(
            {"kind": "percent", "value": 2}, {"kind": "percent", "value": 6},
            is_buy=True, fill_price=60000.0,
        )
        self.assertAlmostEqual(sl, 58800.0)
        self.assertAlmostEqual(tp, 63600.0)
        # Los dos del lado correcto de la entrada -- el bug original dejaba el
        # SL por ENCIMA porque se anclaba al cierre de la vela (63.872).
        self.assertLess(sl, 60000.0)
        self.assertGreater(tp, 60000.0)


class RealBrokerResolutionTests(TestCase):
    """`real_broker_account_for_graph`: a QUÉ exchange se le pregunta.

    Importa acertar. Preguntarle a la cuenta equivocada por una orden que
    nunca estuvo ahí devuelve "no la encuentro", y `_reconcile_order` lee eso
    como LLENADA -- que era exactamente el `10002 Parameter error` de
    `docs/plans/bugs.md`, pero ahora disparado desde un botón del builder en
    vez de desde el worker."""

    class _Account:
        def __init__(self, broker_id, pk=1):
            self.broker_id = broker_id
            self.pk = pk

    class _Subnode:
        def __init__(self, type_id):
            self.type_id = type_id

    class _Nodes:
        def __init__(self, on_candle):
            self._on_candle = on_candle

        def filter(self, **kwargs):
            return list(self._on_candle)

    class _Edge:
        def __init__(self, target_node):
            self.target_node = target_node
            self.target_node_id = id(target_node)

    class _Edges:
        """Imita lo justo del manager: `.filter(...).select_related(...).order_by(...)`
        encadenados y luego iterado."""

        def __init__(self, edges):
            self._edges = edges

        def filter(self, **kwargs):
            return self

        def select_related(self, *args):
            return self

        def order_by(self, *args):
            return self

        def __iter__(self):
            return iter(self._edges)

    class _Graph:
        def __init__(self, on_candle=(), broker_wired=(), data_broker_account=None):
            self.nodes = RealBrokerResolutionTests._Nodes(on_candle)
            self.edges = RealBrokerResolutionTests._Edges(
                [RealBrokerResolutionTests._Edge(n) for n in broker_wired]
            )
            self.data_broker_account = data_broker_account

    def _resolve(self, graph, node=None, subnodes=None, accounts=None):
        """Corre la función con las dos dependencias de `live_manager`
        sustituidas por diccionarios `nodo -> respuesta`."""
        subnodes = subnodes or {}
        accounts = accounts or {}
        with patch("workflows.execution.live_manager.connected_broker_subnode",
                   side_effect=lambda n: subnodes.get(id(n))), \
             patch("workflows.execution.live_manager.resolve_broker_account_for_on_candle",
                   side_effect=lambda n, g: accounts.get(id(n))):
            return order_tracker.real_broker_account_for_graph(graph, node)

    def test_el_nodo_que_colocó_la_orden_gana(self):
        # El patrón "Execute up to" del builder: el broker va cableado al nodo
        # de orden, no al On Candle. Antes solo se miraba el On Candle, así
        # que estas órdenes no se reconciliaban nunca.
        entry_node, trigger = object(), object()
        propia = self._Account("BITUNIX", pk=7)
        graph = self._Graph(on_candle=[trigger])
        resuelta = self._resolve(
            graph, entry_node,
            subnodes={id(entry_node): self._Subnode("bitunix"), id(trigger): self._Subnode("binance")},
            accounts={id(entry_node): propia, id(trigger): self._Account("BINANCE", pk=9)},
        )
        self.assertIs(resuelta, propia)

    def test_sin_sub_nodo_propio_se_cae_al_on_candle(self):
        entry_node, trigger = object(), object()
        del_trigger = self._Account("BINANCE", pk=9)
        graph = self._Graph(on_candle=[trigger])
        resuelta = self._resolve(
            graph, entry_node,
            subnodes={id(trigger): self._Subnode("binance")},
            accounts={id(trigger): del_trigger},
        )
        self.assertIs(resuelta, del_trigger)

    def test_un_sub_nodo_explícito_gana_al_fallback_del_grafo(self):
        # El orden importa: si el nodo de entrada sin sub-nodo resolviera por
        # su cuenta, `graph.data_broker_account` se colaría por delante del
        # sub-nodo Bitunix que el usuario cableó al On Candle.
        entry_node, trigger = object(), object()
        del_trigger = self._Account("BITUNIX", pk=7)
        graph = self._Graph(on_candle=[trigger], data_broker_account=self._Account("BINANCE", pk=9))
        resuelta = self._resolve(
            graph, entry_node,
            subnodes={id(trigger): self._Subnode("bitunix")},
            accounts={id(trigger): del_trigger},
        )
        self.assertIs(resuelta, del_trigger)

    def test_un_nodo_cualquiera_con_broker_cableado_también_cuenta(self):
        # "Execute up to": el broker va enchufado al nodo de orden y el On
        # Candle está pelado. Sin este escalón la UI reportaba "esta
        # estrategia no tiene exchange conectado" para un grafo que SÍ había
        # colocado órdenes reales.
        order_node, trigger = object(), object()
        cuenta = self._Account("BITUNIX", pk=7)
        graph = self._Graph(on_candle=[trigger], broker_wired=[order_node])
        resuelta = self._resolve(
            graph,
            subnodes={id(order_node): self._Subnode("bitunix")},
            accounts={id(order_node): cuenta},
        )
        self.assertIs(resuelta, cuenta)

    def test_el_fallback_del_grafo_es_el_último_recurso(self):
        fallback = self._Account("BITUNIX", pk=7)
        graph = self._Graph(on_candle=[object()], data_broker_account=fallback)
        self.assertIs(self._resolve(graph), fallback)

    def test_paperbroker_en_el_nodo_de_entrada_corta_la_búsqueda(self):
        # Ese nodo colocó contra el simulador. Devolver el fallback real sería
        # preguntarle a Bitunix por la orden "1" del PaperBroker.
        entry_node = object()
        graph = self._Graph(data_broker_account=self._Account("BITUNIX", pk=7))
        resuelta = self._resolve(
            graph, entry_node, subnodes={id(entry_node): self._Subnode("paperbroker")},
        )
        self.assertIsNone(resuelta)

    def test_una_cuenta_PAPER_no_cuenta_como_real(self):
        graph = self._Graph(data_broker_account=self._Account("PAPER", pk=3))
        self.assertIsNone(self._resolve(graph))

    def test_sin_nada_cableado_devuelve_None(self):
        self.assertIsNone(self._resolve(self._Graph()))
