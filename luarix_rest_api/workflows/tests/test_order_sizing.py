"""De dónde sale el capital de una orden, y qué pasa si la cantidad da cero.

Incidente real reportado con logs. Estrategia de LTCUSDT con capital 100;
backtest lanzado a mano con capital 1000 y -- por error -- símbolo BTCUSDT. El
log del worker:

    [FILL] ENTRY BUY qty=0.0000 price=63487.88 balance=1000.00
    [FILL] ENTRY BUY qty=0.0000 price=63230.82 balance=1000.00
    [FILL] TP SELL   qty=0.0000 price=63863.13 balance=1000.00

Cinco entradas, cinco take-profits, y el balance clavado en 1000.00. Tres
defectos encadenados, uno por clase de test de este archivo.
"""

from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase

from app.brokers.paper import OrderSide, OrderStatus, OrderType, PaperOrder
from app.core.models.market import Candle
from workflows.execution.nodes._shared import resolve_capital
from workflows.execution.nodes.execution import _sized_quantity
from workflows.execution.types import ExecutionState
from workflows.tests._fakes import FakeGraph, FakeNode, FakeRun, FakeStrategy


class _FakeBacktestRun:
    def __init__(self, initial_capital):
        self.initial_capital = initial_capital


class _FakeBacktestRunQuerySet:
    def __init__(self, run):
        self._run = run

    def first(self):
        return self._run


class _RunConBacktest(FakeRun):
    """`FakeRun` + la relación inversa `backtest_runs` que `resolve_capital`
    consulta para saber si esta corrida es un backtest."""

    def __init__(self, initial_capital=None, strategy_capital=100.0):
        super().__init__(graph=FakeGraph(strategy=FakeStrategy(capital=strategy_capital)))
        self.backtest_runs = _FakeBacktestRunQuerySet(
            _FakeBacktestRun(initial_capital) if initial_capital is not None else None
        )


def _state(initial_capital=None, strategy_capital=100.0) -> ExecutionState:
    return ExecutionState(
        tick=None, df=None, node_outputs={},
        run=_RunConBacktest(initial_capital, strategy_capital),
    )


class ResolveCapitalTests(TestCase):
    """1) El capital de una orden en un backtest es el del BACKTEST."""

    def test_en_un_backtest_manda_el_capital_del_backtest(self):
        # `PaperBacktestRunner` arranca el broker Y las estadísticas con
        # `run.initial_capital`; dimensionar las órdenes con el de la
        # estrategia eran dos números distintos para la misma cosa.
        self.assertEqual(resolve_capital(_state(initial_capital=1000.0, strategy_capital=100.0)), 1000.0)

    def test_sin_backtest_manda_el_de_la_estrategia(self):
        self.assertEqual(resolve_capital(_state(initial_capital=None, strategy_capital=250.0)), 250.0)

    def test_un_capital_de_backtest_en_cero_no_gana(self):
        # `0` no es "el usuario eligió cero", es un campo sin rellenar.
        self.assertEqual(resolve_capital(_state(initial_capital=0, strategy_capital=250.0)), 250.0)


class CantidadCeroTests(TestCase):
    """2) Una orden de cantidad cero no es una orden."""

    def test_el_caso_del_reporte_no_coloca_nada(self):
        # capital 100 x 2% = 2 USD; a 63.487 el BTC, `calc_quantity` redondea
        # a 4 decimales -> exactamente 0.0. Antes se colocaba igual.
        node = FakeNode({"size_pct": 2})
        self.assertIsNone(_sized_quantity(node, _state(strategy_capital=100.0), 63487.88, "BTCUSDT"))

    def test_con_el_capital_del_backtest_si_sale_una_cantidad_real(self):
        # El mismo nodo, el mismo precio, pero con los 1000 que el usuario
        # escribió al lanzar el backtest: 20 USD -> 0.0003 BTC.
        node = FakeNode({"size_pct": 2})
        cantidad = _sized_quantity(node, _state(initial_capital=1000.0), 63487.88, "BTCUSDT")
        self.assertAlmostEqual(cantidad, 0.0003)

    def test_un_par_barato_con_el_mismo_capital_si_da(self):
        # Y aquí está el porqué de que nadie lo notara antes: sobre LTCUSDT
        # (~63 USD), que es el par REAL de esa estrategia, 2 USD son 0.03 LTC.
        # El redondeo solo muerde en activos caros.
        node = FakeNode({"size_pct": 2})
        self.assertAlmostEqual(_sized_quantity(node, _state(strategy_capital=100.0), 63.0, "LTCUSDT"), 0.03)


class PaperBrokerNoCruzaSimbolosTests(TestCase):
    """3) Una vela solo llena órdenes de su mismo par."""

    def _orden(self, symbol, price):
        return PaperOrder(
            symbol=symbol, side=OrderSide.BUY, type=OrderType.LIMIT, quantity=Decimal("1"),
            price=Decimal(str(price)), status=OrderStatus.NEW, order_id=1,
        )

    def _vela(self, symbol, low, high):
        return Candle(
            symbol=symbol, timeframe="1h", open_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
            open=high, high=high, low=low, close=high, volume=1.0,
        )

    def _filled(self, order, candle) -> bool:
        from app.brokers.paper import PaperBroker
        return PaperBroker(initial_balance=1000.0)._filled(order, candle)

    def test_una_vela_de_btc_no_llena_una_orden_de_ltc(self):
        # El fallo original: una límite de LTC a 63 se llenaba con la primera
        # vela de BTC, porque CUALQUIER precio de BTC está por encima.
        orden_ltc = self._orden("LTCUSDT", 63.0)
        vela_btc = self._vela("BTCUSDT", 63000.0, 64000.0)
        self.assertFalse(self._filled(orden_ltc, vela_btc))

    def test_su_propia_vela_si_la_llena(self):
        orden_ltc = self._orden("LTCUSDT", 63.0)
        vela_ltc = self._vela("LTCUSDT", 62.0, 64.0)
        self.assertTrue(self._filled(orden_ltc, vela_ltc))

    def test_el_casing_no_importa(self):
        # Los símbolos llegan por varios caminos (config del nodo,
        # `Instrument.pk`, el broker) y no todos garantizan el mismo casing.
        self.assertTrue(self._filled(self._orden("btcusdt", 63000.0), self._vela("BTCUSDT", 62000.0, 64000.0)))
