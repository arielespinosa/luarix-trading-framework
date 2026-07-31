"""Cobertura directa de `workflows/execution/warmup.py` -- confirma que cada
calculador replica EXACTAMENTE el `require_min_rows(...)` real que
`pandas_luarix` exige (ver los accessors citados en el propio módulo), no un
estimado aparte que podría desviarse con el tiempo."""

from unittest import TestCase

from workflows.execution.warmup import warmup_candles
from workflows.tests._fakes import FakeEdge, FakeSourceNode


class _FakeNode:
    def __init__(self, type_id, pk=1, config=None):
        self.type_id = type_id
        self.pk = pk
        self.config = config or {}


class UnknownTypeTests(TestCase):
    def test_unregistered_type_id_returns_zero(self):
        node = _FakeNode("print")
        self.assertEqual(warmup_candles(node, {}), 0)


class ClassicIndicatorWarmupTests(TestCase):
    def test_bollinger_bands_default_period(self):
        node = _FakeNode("bollinger-bands")
        self.assertEqual(warmup_candles(node, {}), 20)

    def test_bollinger_bands_custom_period(self):
        node = _FakeNode("bollinger-bands", config={"period": 50})
        self.assertEqual(warmup_candles(node, {}), 50)

    def test_bollinger_bands_blank_period_falls_back_to_default(self):
        node = _FakeNode("bollinger-bands", config={"period": ""})
        self.assertEqual(warmup_candles(node, {}), 20)

    def test_bollinger_bands_unresolved_expression_token_falls_back_to_default(self):
        # Sin `state`/tick en tiempo de compilación no hay forma de resolver
        # un token `{{ $node[...] }}` -- degrada al mismo default documentado.
        node = _FakeNode("bollinger-bands", config={"period": "{{ $node['x'].period }}"})
        self.assertEqual(warmup_candles(node, {}), 20)

    def test_ema_default_period(self):
        self.assertEqual(warmup_candles(_FakeNode("ema"), {}), 20)

    def test_rsi_default_period(self):
        self.assertEqual(warmup_candles(_FakeNode("rsi"), {}), 14)

    def test_atr_default_period(self):
        self.assertEqual(warmup_candles(_FakeNode("atr"), {}), 14)

    def test_stochastic_sums_k_and_d_period(self):
        node = _FakeNode("stochastic", config={"kPeriod": 14, "dPeriod": 3})
        self.assertEqual(warmup_candles(node, {}), 17)

    def test_stochastic_defaults(self):
        self.assertEqual(warmup_candles(_FakeNode("stochastic"), {}), 17)


class DivergenceWarmupTests(TestCase):
    def test_defaults_stochastic_term_dominates(self):
        # length=5 -> 11; stochastic_length+stochastic_d_length = 14+3 = 17 -- domina.
        node = _FakeNode("bullish-divergence")
        self.assertEqual(warmup_candles(node, {}), 17)

    def test_large_length_dominates_over_stochastic(self):
        node = _FakeNode("bearish-divergence", config={"length": 30})
        self.assertEqual(warmup_candles(node, {}), 61)  # 30*2+1


class SwingLookbackWarmupTests(TestCase):
    """swing-high/swing-low/hh/ll/hl/lh comparten la misma fórmula --
    `lookback` (default 5, el mismo default que declara el catálogo/
    executor, NO el 50 del propio accessor de pandas_luarix)."""

    def test_swing_high_default_lookback(self):
        self.assertEqual(warmup_candles(_FakeNode("swing-high"), {}), 11)  # 5*2+1

    def test_swing_low_custom_lookback(self):
        node = _FakeNode("swing-low", config={"lookback": 10})
        self.assertEqual(warmup_candles(node, {}), 21)

    def test_hh_shares_same_formula(self):
        self.assertEqual(warmup_candles(_FakeNode("hh"), {}), 11)

    def test_ll_shares_same_formula(self):
        self.assertEqual(warmup_candles(_FakeNode("ll"), {}), 11)

    def test_hl_shares_same_formula(self):
        self.assertEqual(warmup_candles(_FakeNode("hl"), {}), 11)

    def test_lh_shares_same_formula(self):
        self.assertEqual(warmup_candles(_FakeNode("lh"), {}), 11)


class StructureTrendWarmupTests(TestCase):
    def test_default_length(self):
        self.assertEqual(warmup_candles(_FakeNode("structure-trend"), {}), 101)  # 50*2+1

    def test_custom_length(self):
        node = _FakeNode("structure-trend", config={"length": 20})
        self.assertEqual(warmup_candles(node, {}), 41)


class BosChochWarmupTests(TestCase):
    def test_bos_default_lookback(self):
        self.assertEqual(warmup_candles(_FakeNode("bos"), {}), 101)  # 50*2+1

    def test_choch_shares_same_formula(self):
        node = _FakeNode("choch", config={"lookback": 10})
        self.assertEqual(warmup_candles(node, {}), 21)


class VolatilityRegimeWarmupTests(TestCase):
    def test_expansion_default_atr_period(self):
        self.assertEqual(warmup_candles(_FakeNode("expansion"), {}), 201)  # 200+1

    def test_expansion_custom_atr_period(self):
        node = _FakeNode("expansion", config={"atr_period": 50})
        self.assertEqual(warmup_candles(node, {}), 51)

    def test_consolidation_default_takes_max_of_window_and_atr_period(self):
        self.assertEqual(warmup_candles(_FakeNode("consolidation"), {}), 201)  # max(10,200)+1

    def test_consolidation_large_window_dominates(self):
        node = _FakeNode("consolidation", config={"window": 300, "atr_period": 200})
        self.assertEqual(warmup_candles(node, {}), 301)


class OrderBlockWarmupTests(TestCase):
    def test_bullish_ob_default_takes_max(self):
        self.assertEqual(warmup_candles(_FakeNode("bullish-ob"), {}), 201)  # max(101, 201)

    def test_bearish_ob_large_lookback_dominates(self):
        node = _FakeNode("bearish-ob", config={"lookback": 150, "atr_period": 200})
        self.assertEqual(warmup_candles(node, {}), 301)  # 150*2+1 > 200+1


class LiquiditySweepWarmupTests(TestCase):
    def test_default_takes_conservative_max(self):
        self.assertEqual(warmup_candles(_FakeNode("liquidity-sweep"), {}), 201)


class FairValueGapsWarmupTests(TestCase):
    def test_no_size_filter_needs_only_three_rows(self):
        node = _FakeNode("fvg-bullish", config={"min_gap_atr_multiple": 0.0})
        self.assertEqual(warmup_candles(node, {}), 3)

    def test_default_min_gap_atr_multiple_is_zero_needs_only_three_rows(self):
        self.assertEqual(warmup_candles(_FakeNode("fvg-bearish"), {}), 3)

    def test_size_filter_enabled_needs_atr_period_plus_one(self):
        node = _FakeNode("fvg-bullish", config={"min_gap_atr_multiple": 0.5, "atr_period": 200})
        self.assertEqual(warmup_candles(node, {}), 201)


class EqualHighLowWarmupTests(TestCase):
    """Los parámetros reales viven en el sub-nodo "algorithm" conectado, no
    en el `config` del propio nodo -- mismo patrón que
    `smc.py::_connected_algorithm_subnode`, resuelto acá contra
    `edges_by_target` en vez de `state`."""

    def _edges_by_target(self, node_pk, subnode_edge):
        return {node_pk: [subnode_edge]} if subnode_edge else {}

    def test_no_algorithm_subnode_connected_returns_zero(self):
        node = _FakeNode("equal-high", pk=7)
        self.assertEqual(warmup_candles(node, {}), 0)

    def test_atr_pivot_subnode_default_config(self):
        subnode = FakeSourceNode("algo", type_id="equal-level-atr-pivot", node_kind="subnode")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="algorithm")
        edge.source_node = subnode
        node = _FakeNode("equal-high", pk=7)
        edges_by_target = self._edges_by_target(7, edge)
        # max(3*2+1, 200+1) = max(7, 201) = 201
        self.assertEqual(warmup_candles(node, edges_by_target), 201)

    def test_atr_pivot_subnode_custom_config_lookback_dominates(self):
        subnode = FakeSourceNode(
            "algo", type_id="equal-level-atr-pivot", node_kind="subnode",
            config={"lookback": 150, "atr_period": 200},
        )
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="algorithm")
        edge.source_node = subnode
        node = _FakeNode("equal-low", pk=7)
        edges_by_target = self._edges_by_target(7, edge)
        self.assertEqual(warmup_candles(node, edges_by_target), 301)  # 150*2+1

    def test_price_proximity_subnode_default_config(self):
        subnode = FakeSourceNode("algo", type_id="equal-level-price-proximity", node_kind="subnode")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="algorithm")
        edge.source_node = subnode
        node = _FakeNode("equal-high", pk=7)
        edges_by_target = self._edges_by_target(7, edge)
        self.assertEqual(warmup_candles(node, edges_by_target), 11)  # 5*2+1

    def test_unrecognized_subnode_type_returns_zero(self):
        subnode = FakeSourceNode("algo", type_id="some-future-algorithm", node_kind="subnode")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="algorithm")
        edge.source_node = subnode
        node = _FakeNode("equal-high", pk=7)
        edges_by_target = self._edges_by_target(7, edge)
        self.assertEqual(warmup_candles(node, edges_by_target), 0)

    def test_edge_to_wrong_port_is_ignored(self):
        subnode = FakeSourceNode("algo", type_id="equal-level-atr-pivot", node_kind="subnode")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="in")  # no es "algorithm"
        edge.source_node = subnode
        node = _FakeNode("equal-high", pk=7)
        edges_by_target = self._edges_by_target(7, edge)
        self.assertEqual(warmup_candles(node, edges_by_target), 0)

    def test_non_subnode_source_on_algorithm_port_is_ignored(self):
        source = FakeSourceNode("regular", type_id="equal-level-atr-pivot", node_kind="standard")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="algorithm")
        edge.source_node = source
        node = _FakeNode("equal-high", pk=7)
        edges_by_target = self._edges_by_target(7, edge)
        self.assertEqual(warmup_candles(node, edges_by_target), 0)


class DemandZoneWarmupTests(TestCase):
    def test_no_origin_subnode_connected_returns_zero(self):
        node = _FakeNode("demand-zone", pk=3)
        self.assertEqual(warmup_candles(node, {}), 0)

    def test_fractal_origin_default_length(self):
        subnode = FakeSourceNode("origin", type_id="demand-zone-origin-fractal", node_kind="subnode")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="origin")
        edge.source_node = subnode
        node = _FakeNode("demand-zone", pk=3)
        self.assertEqual(warmup_candles(node, {3: [edge]}), 11)  # 5*2+1

    def test_fractal_origin_custom_length(self):
        subnode = FakeSourceNode(
            "origin", type_id="demand-zone-origin-fractal", node_kind="subnode", config={"length": 20},
        )
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="origin")
        edge.source_node = subnode
        node = _FakeNode("demand-zone", pk=3)
        self.assertEqual(warmup_candles(node, {3: [edge]}), 41)

    def test_unrecognized_origin_type_returns_zero(self):
        subnode = FakeSourceNode("origin", type_id="some-future-origin", node_kind="subnode")
        edge = FakeEdge(source_node_id=99, client_id="e1", target_port="origin")
        edge.source_node = subnode
        node = _FakeNode("demand-zone", pk=3)
        self.assertEqual(warmup_candles(node, {3: [edge]}), 0)
