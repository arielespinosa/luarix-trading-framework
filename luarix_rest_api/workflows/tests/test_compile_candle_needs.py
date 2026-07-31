"""Cobertura DB-real de `enumerate_candle_needs` -- el resto de
`test_compile.py` mockea esta función para probar solo la orquestación de
`compile_strategy`; acá se ejercita contra un grafo real (nodos/aristas
verdaderos) para probar la lógica que sí cambió en el plan de perf de
backtesting: la clave ahora incluye símbolo (antes un `get-candles` con
símbolo distinto al de la estrategia era invisible), el override
`config.broker` por nodo se respeta, y cada need trae el warm-up máximo que
sus consumidores directos piden (`workflows/execution/warmup.py`)."""

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.compile import enumerate_candle_needs
from workflows.models import NodeDefinition, WorkflowEdge, WorkflowGraph, WorkflowNode
from workflows.models.execution import WorkflowRunMode

_FAKE_ACCOUNT = MagicMock(broker_id="BINANCE")


def _patched_broker_resolution():
    return patch(
        "workflows.execution.compile.resolve_broker_account_for_on_candle", return_value=_FAKE_ACCOUNT,
    )


class CandleNeedsSetupMixin:
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="candle-needs-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Candle Needs Test Strategy", symbol=self.instrument, capital=1000.0,
            start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Candle Needs Test Graph")

    def _node(self, type_id, config=None, client_id=None):
        return WorkflowNode.objects.create(
            graph=self.graph, client_id=client_id or type_id, type=NodeDefinition.objects.get(pk=type_id),
            config=config or {},
        )

    def _edge(self, source, target, target_port="in", client_id=None):
        return WorkflowEdge.objects.create(
            graph=self.graph, client_id=client_id or f"e-{source.pk}-{target.pk}",
            source_node=source, target_node=target, target_port=target_port,
        )

    def _needs_by_key(self, mode=WorkflowRunMode.MANUAL, account=None):
        with _patched_broker_resolution():
            needs = enumerate_candle_needs(self.graph, mode, account)
        return {(n.provider, n.symbol, n.timeframe): n for n in needs}


class SymbolAwareCandleNeedsTests(CandleNeedsSetupMixin, TestCase):
    def test_get_candles_with_explicit_symbol_gets_its_own_need(self):
        """El bug real que motivó esto: un `get-candles` de un símbolo
        DISTINTO al de la estrategia quedaba invisible -- misma clave
        `(provider, timeframe)` que el trigger, sin `symbol`."""
        self._node("get-candles", config={"symbol": "ETHUSDT", "timeframe": "1h"})
        needs = self._needs_by_key()
        self.assertIn((None, "ETHUSDT", "1h"), needs)

    def test_get_candles_without_symbol_inherits_strategy_symbol(self):
        self._node("get-candles", config={"timeframe": "1h"})
        needs = self._needs_by_key()
        self.assertIn((None, "BTCUSDT", "1h"), needs)

    def test_on_candle_always_uses_strategy_symbol(self):
        self._node("on-candle", config={"timeframe": "4h"})
        needs = self._needs_by_key()
        self.assertIn(("binance", "BTCUSDT", "4h"), needs)

    def test_two_get_candles_different_symbols_produce_two_needs(self):
        self._node("get-candles", config={"symbol": "ETHUSDT", "timeframe": "1h"}, client_id="gc-eth")
        self._node("get-candles", config={"symbol": "SOLUSDT", "timeframe": "1h"}, client_id="gc-sol")
        needs = self._needs_by_key()
        self.assertIn((None, "ETHUSDT", "1h"), needs)
        self.assertIn((None, "SOLUSDT", "1h"), needs)
        self.assertEqual(len(needs), 2)


class BrokerOverrideCandleNeedsTests(CandleNeedsSetupMixin, TestCase):
    """Modo BACKTEST a propósito -- es el único donde `_get_candles_account`
    usa directamente la cuenta pasada (la del propio `BacktestRun`) en vez
    de resolverla contra `graph.data_broker_account`/un trigger `on-candle`
    real (ver `compile.py::_get_candles_account`), así que no hace falta
    armar un grafo con trigger para ejercitar el override por nodo."""

    def test_broker_override_matching_the_resolved_account_keeps_it(self):
        self._node("get-candles", config={"symbol": "ETHUSDT", "timeframe": "1h", "broker": "binance"})
        needs = self._needs_by_key(mode=WorkflowRunMode.BACKTEST, account=_FAKE_ACCOUNT)
        need = needs[("binance", "ETHUSDT", "1h")]
        self.assertIs(need.broker_account, _FAKE_ACCOUNT)

    def test_broker_override_not_matching_resolved_account_drops_the_account(self):
        """Sin credenciales reales de KuCoin conectadas (la cuenta de datos
        resuelta es de Binance), no hay forma válida de auto-completar esa
        partición -- `broker_account=None` a propósito, para que
        `compile_strategy` lo reporte como "falta un broker real conectado"
        en vez de arriesgarse a usar las credenciales equivocadas."""
        self._node("get-candles", config={"symbol": "ETHUSDT", "timeframe": "1h", "broker": "kucoin"})
        needs = self._needs_by_key(mode=WorkflowRunMode.BACKTEST, account=_FAKE_ACCOUNT)
        need = needs[("kucoin", "ETHUSDT", "1h")]
        self.assertIsNone(need.broker_account)

    def test_no_override_uses_the_resolved_account_provider(self):
        self._node("get-candles", config={"symbol": "ETHUSDT", "timeframe": "1h"})
        needs = self._needs_by_key(mode=WorkflowRunMode.BACKTEST, account=_FAKE_ACCOUNT)
        need = needs[("binance", "ETHUSDT", "1h")]
        self.assertIs(need.broker_account, _FAKE_ACCOUNT)


class WarmupWiringCandleNeedsTests(CandleNeedsSetupMixin, TestCase):
    def test_on_candle_need_reflects_max_warmup_of_direct_consumers(self):
        trigger = self._node("on-candle", config={"timeframe": "4h"})
        bb = self._node("bollinger-bands", config={"period": 50})
        ema = self._node("ema", config={"period": 20})
        self._edge(trigger, bb)
        self._edge(trigger, ema)

        needs = self._needs_by_key()
        need = needs[("binance", "BTCUSDT", "4h")]
        self.assertEqual(need.warmup_candles, 50)  # BB(50) > EMA(20)

    def test_need_with_no_consumers_has_zero_warmup(self):
        self._node("on-candle", config={"timeframe": "4h"})
        needs = self._needs_by_key()
        need = needs[("binance", "BTCUSDT", "4h")]
        self.assertEqual(need.warmup_candles, 0)

    def test_get_candles_need_reflects_its_own_consumers_not_the_triggers(self):
        trigger = self._node("on-candle", config={"timeframe": "4h"})
        bb_on_trigger = self._node("bollinger-bands", config={"period": 500}, client_id="bb-trigger")
        self._edge(trigger, bb_on_trigger)

        get_candles = self._node("get-candles", config={"symbol": "ETHUSDT", "timeframe": "1h"})
        ema_on_get_candles = self._node("ema", config={"period": 30}, client_id="ema-gc")
        self._edge(get_candles, ema_on_get_candles)

        needs = self._needs_by_key()
        # Sin override propio en el get-candles, hereda el proveedor de la
        # cuenta que `_get_candles_account` resolvió -- acá, la del trigger
        # `on-candle` (ver `resolve_broker_account_for_on_candle`, mockeado
        # a `_FAKE_ACCOUNT`/"binance" en `setUp`).
        eth_need = needs[("binance", "ETHUSDT", "1h")]
        btc_need = needs[("binance", "BTCUSDT", "4h")]
        # `_resolve_upstream_candles` es de UN SOLO SALTO -- el BB(500) del
        # trigger BTC no debe filtrarse al need de ETH del get-candles.
        self.assertEqual(eth_need.warmup_candles, 30)
        self.assertEqual(btc_need.warmup_candles, 500)

    def test_indirect_consumer_two_hops_away_does_not_count(self):
        """`resolve_df` solo mira la arista de entrada DIRECTA de un nodo --
        un indicador colgado de OTRO indicador (no de un get-candles/
        on-candle) no consume velas por esa arista, así que no debe aportar
        warm-up a este need."""
        trigger = self._node("on-candle", config={"timeframe": "4h"})
        bb = self._node("bollinger-bands", config={"period": 10})
        self._edge(trigger, bb)
        # Un nodo colgado de BB, no del trigger -- dos saltos de distancia.
        downstream = self._node("ema", config={"period": 999}, client_id="ema-downstream")
        self._edge(bb, downstream)

        needs = self._needs_by_key()
        need = needs[("binance", "BTCUSDT", "4h")]
        self.assertEqual(need.warmup_candles, 10)  # no 999

    def test_equal_high_warmup_reads_connected_algorithm_subnode(self):
        trigger = self._node("on-candle", config={"timeframe": "4h"})
        equal_high = self._node("equal-high")
        self._edge(trigger, equal_high)
        algo = self._node("equal-level-atr-pivot", config={"lookback": 3, "atr_period": 200}, client_id="algo")
        self._edge(algo, equal_high, target_port="algorithm")

        needs = self._needs_by_key()
        need = needs[("binance", "BTCUSDT", "4h")]
        self.assertEqual(need.warmup_candles, 201)  # max(3*2+1, 200+1)
