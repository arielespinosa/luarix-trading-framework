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
