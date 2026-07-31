from unittest import TestCase

import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401  (registra el accessor df.smc)

from workflows.execution.nodes.smc import (
    BearishOrderBlockExecutor,
    BosExecutor,
    BullishOrderBlockExecutor,
    ChochExecutor,
    EqualHighExecutor,
    EqualLowExecutor,
    FvgBearishExecutor,
    FvgBullishExecutor,
    LiquiditySweepExecutor,
)
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, FakeRun


def _sine_with_spike_df(n: int = 260, seed: int = 7) -> pd.DataFrame:
    """Mismo shape que el fixture de pandas_luarix/test_pandas_luarix.py --
    picos naturales del seno + un par engineered (bars 30/150) muy por
    encima del rango natural, para tener pivotes reales verificables."""
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    price = 100 + 15 * np.sin(2 * np.pi * t / 20) + rng.normal(0, 0.05, n)
    close = price
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0.05, 0.15, n)
    low = np.minimum(open_, close) - rng.uniform(0.05, 0.15, n)
    volume = np.full(n, 100.0)
    dates = pd.date_range("2024-01-01", periods=n, freq="1h")
    df = pd.DataFrame({
        "date": dates, "open": open_, "high": high, "low": low, "close": close, "volume": volume,
    })
    df.loc[30, ["open", "close", "high", "low"]] = [129.0, 129.5, 130.00, 128.8]
    df.loc[150, ["open", "close", "high", "low"]] = [129.0, 129.6, 130.02, 128.9]
    return df.set_index("date", drop=False)


def _algorithm_edge(type_id: str, config: dict) -> FakeEdge:
    return FakeEdge(
        source_node_id=1, client_id="algo", target_port="algorithm",
        type_id=type_id, node_kind="subnode", config=config,
    )


class EqualHighExecutorTests(TestCase):
    def test_no_algorithm_subnode_connected_returns_empty_output_not_crash(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_sine_with_spike_df(), run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "equal_levels")

    def test_unrecognized_algorithm_subnode_type_returns_empty_output(self):
        node = FakeNode(config={}, incoming_edges=[_algorithm_edge("some-future-algorithm", {})])
        state = ExecutionState(tick=None, df=_sine_with_spike_df(), run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_no_candles_available_returns_empty_output_not_crash(self):
        """`resolve_df` -> `None` (Execute standalone sin trigger/candle-source
        conectado en esta pasada) -- mismo patrón de guarda que swing-high/low."""
        node = FakeNode(config={}, incoming_edges=[_algorithm_edge("equal-level-atr-pivot", {})])
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_output_not_crash(self):
        node = FakeNode(config={}, incoming_edges=[_algorithm_edge("equal-level-atr-pivot", {"lookback": 50})])
        tiny_df = _sine_with_spike_df().head(5)
        state = ExecutionState(tick=None, df=tiny_df, run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_atr_pivot_subnode_reads_its_own_config_not_hardcoded(self):
        """`equal_threshold` REALMENTE viene del sub-nodo, no de un default
        hardcodeado en el executor -- un umbral casi imposible de cumplir
        debe encontrar estrictamente menos grupos (los picos del seno no
        son EXACTAMENTE iguales, solo muy cercanos) que uno permisivo."""
        df = _sine_with_spike_df()
        state_a = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        node_tight = FakeNode(
            config={"max_distance_pct": 0},
            incoming_edges=[_algorithm_edge("equal-level-atr-pivot", {"lookback": 5, "equal_threshold": 0.0001})],
        )
        tight = EqualHighExecutor().execute(node_tight, state_a).output

        state_b = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        node_loose = FakeNode(
            config={"max_distance_pct": 0},
            incoming_edges=[_algorithm_edge("equal-level-atr-pivot", {"lookback": 5, "equal_threshold": 5.0})],
        )
        loose = EqualHighExecutor().execute(node_loose, state_b).output

        self.assertLess(len(tight), len(loose))

    def test_price_proximity_subnode_finds_the_engineered_pair(self):
        df = _sine_with_spike_df()
        node = FakeNode(
            config={"max_distance_pct": 0},
            incoming_edges=[_algorithm_edge(
                "equal-level-price-proximity", {"lookback": 5, "tolerance_pct": 0.3},
            )],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        highs = {round(r["high"], 2) for r in result.output}
        self.assertIn(130.00, highs)
        self.assertIn(130.02, highs)

    def test_price_proximity_search_window_restricts_candidates(self):
        """Mismo caso verificado en pandas_luarix -- acá se prueba que el
        executor REALMENTE lee `search_window` del sub-nodo y se lo pasa a
        la librería, no que la librería lo soporte (ya verificado allá)."""
        df = _sine_with_spike_df()
        node = FakeNode(
            config={"max_distance_pct": 0},
            incoming_edges=[_algorithm_edge(
                "equal-level-price-proximity", {"lookback": 5, "tolerance_pct": 0.3, "search_window": 40},
            )],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        highs = {round(r["high"], 2) for r in result.output}
        self.assertNotIn(130.00, highs)
        self.assertNotIn(130.02, highs)

    def test_blank_subnode_config_values_fall_back_gracefully_not_crash(self):
        """Campos numéricos vaciados en el panel del sub-nodo (`""`, no la
        clave ausente) -- mismo patrón de crash ya arreglado en Market
        Structure, verificado acá para el sub-nodo Algorithm."""
        df = _sine_with_spike_df()
        node = FakeNode(
            config={"max_distance_pct": 0},
            incoming_edges=[_algorithm_edge(
                "equal-level-atr-pivot", {"lookback": "", "atr_period": "", "equal_threshold": ""},
            )],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = EqualHighExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)

    def test_include_mitigated_is_a_parent_param_not_hardcoded(self):
        """`include_mitigated` vive en el nodo PADRE (aplica sin importar
        qué algoritmo se conectó), no en cada sub-nodo -- ver la migración."""
        df = _sine_with_spike_df()
        base_edges = [_algorithm_edge("equal-level-atr-pivot", {"lookback": 5})]

        node_default = FakeNode(config={"max_distance_pct": 0}, incoming_edges=base_edges)
        state_default = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        excluded = EqualHighExecutor().execute(node_default, state_default).output

        node_included = FakeNode(
            config={"max_distance_pct": 0, "include_mitigated": True}, incoming_edges=base_edges,
        )
        state_included = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        included = EqualHighExecutor().execute(node_included, state_included).output

        self.assertGreaterEqual(len(included), len(excluded))

    def test_include_mitigated_as_expression_resolves_from_another_node(self):
        """`include_mitigated` (nodo padre) ahora es `expression_toggle` --
        el token referencia un SEGUNDO nodo conectado, distinto del sub-nodo
        Algorithm (que sigue enganchado por el puerto "algorithm")."""
        df = _sine_with_spike_df()
        edges = [
            _algorithm_edge("equal-level-atr-pivot", {"lookback": 5}),
            FakeEdge(source_node_id=2, client_id="flag", target_port="flag"),
        ]
        node = FakeNode(
            config={"max_distance_pct": 0, "include_mitigated": '{{ $node["flag"].json.value }}'},
            incoming_edges=edges,
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={2: NodeExecutionResult(output=True)})

        result = EqualHighExecutor().execute(node, state)

        excluded_state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        excluded = EqualHighExecutor().execute(
            FakeNode(config={"max_distance_pct": 0}, incoming_edges=[edges[0]]), excluded_state
        ).output

        self.assertGreaterEqual(len(result.output), len(excluded))

    def test_max_distance_pct_as_expression_resolves_from_another_node(self):
        df = _sine_with_spike_df()
        edges = [
            _algorithm_edge("equal-level-atr-pivot", {"lookback": 5}),
            FakeEdge(source_node_id=2, client_id="dist", target_port="dist"),
        ]
        node = FakeNode(
            config={"max_distance_pct": '{{ $node["dist"].json.value }}'},
            incoming_edges=edges,
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={2: NodeExecutionResult(output=0)})

        result = EqualHighExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)


class EqualLowExecutorTests(TestCase):
    def test_no_algorithm_subnode_connected_returns_empty_output_not_crash(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_sine_with_spike_df(), run=FakeRun(), node_outputs={})

        result = EqualLowExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "equal_levels")

    def test_price_proximity_subnode_runs_on_lows(self):
        df = _sine_with_spike_df()
        node = FakeNode(
            config={"max_distance_pct": 0},
            incoming_edges=[_algorithm_edge(
                "equal-level-price-proximity", {"lookback": 5, "tolerance_pct": 0.3},
            )],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = EqualLowExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)


def _bos_then_choch_df() -> pd.DataFrame:
    """Mismo fixture (y mismos resultados verificados empíricamente) que
    `pandas_luarix/test_pandas_luarix.py::_bos_then_choch_df` -- BOS
    (direction=1) en la posición 12, CHOCH (direction=-1) en la 20."""
    bars = [
        (105, 100), (104, 99), (103, 98), (102, 95),
        (103, 96), (104, 97), (105, 98), (108, 101), (110, 103),
        (109, 102), (108, 101), (107, 100),
        (111, 109), (112, 110), (113, 111),
        (112, 108), (111, 106), (110, 104), (109, 101),
        (108, 98), (100, 90), (95, 85),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    high = np.array([b[0] for b in bars], dtype=float)
    low = np.array([b[1] for b in bars], dtype=float)
    close = (high + low) / 2.0
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame(
        {"date": idx, "open": open_, "high": high, "low": low, "close": close, "volume": [1.0] * len(bars)},
        index=idx,
    )


def _wick_only_break_df() -> pd.DataFrame:
    """Mismo fixture que `test_bos_choch_confluence_filter_rejects_wick_only_break`
    en pandas_luarix -- una vela que técnicamente cruza el nivel pero con
    cuerpo apenas alcista y mecha larga hacia abajo."""
    data = [
        (95, 100, 94, 99),
        (99, 110, 98, 109),
        (109, 105, 100, 102),
        (105, 111, 95, 110.5),
    ]
    idx = pd.date_range("2024-01-01", periods=len(data), freq="h")
    return pd.DataFrame({
        "date": idx,
        "open": [r[0] for r in data], "high": [r[1] for r in data],
        "low": [r[2] for r in data], "close": [r[3] for r in data],
        "volume": [1.0] * len(data),
    }, index=idx)


class BosExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={"lookback": 3})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = BosExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "structure_events")

    def test_insufficient_rows_returns_empty_output_not_crash(self):
        node = FakeNode(config={"lookback": 50})
        tiny_df = _bos_then_choch_df().head(3)
        state = ExecutionState(tick=None, df=tiny_df, run=FakeRun(), node_outputs={})

        result = BosExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_blank_lookback_config_falls_back_gracefully_not_crash(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={})

        result = BosExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)

    def test_finds_the_exact_bos_event_not_the_choch(self):
        node = FakeNode(config={"lookback": 3})
        state = ExecutionState(tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={})

        result = BosExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["structure_type"], "BOS")
        self.assertEqual(result.output[0]["direction"], 1)

    def test_confluence_filter_is_read_from_config_not_hardcoded(self):
        df = _wick_only_break_df()
        node_off = FakeNode(config={"lookback": 1, "confluence_filter": False})
        state_off = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        without_filter = BosExecutor().execute(node_off, state_off).output

        node_on = FakeNode(config={"lookback": 1, "confluence_filter": True})
        state_on = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        with_filter = BosExecutor().execute(node_on, state_on).output

        self.assertEqual(len(without_filter), 1)
        self.assertEqual(with_filter, [])

    def test_lookback_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        state = ExecutionState(
            tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)}
        )

        result = BosExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["structure_type"], "BOS")

    def test_confluence_filter_as_expression_resolves_from_another_node(self):
        df = _wick_only_break_df()
        node = FakeNode(
            config={"lookback": 1, "confluence_filter": '{{ $node["flag"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="flag")],
        )
        state = ExecutionState(
            tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=True)}
        )

        result = BosExecutor().execute(node, state)

        self.assertEqual(result.output, [])  # confluence_filter=True excluye la ruptura de solo mecha


class ChochExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={"lookback": 3})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = ChochExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "structure_events")

    def test_finds_the_exact_choch_event_not_the_bos(self):
        node = FakeNode(config={"lookback": 3})
        state = ExecutionState(tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={})

        result = ChochExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["structure_type"], "CHOCH")
        self.assertEqual(result.output[0]["direction"], -1)

    def test_lookback_as_expression_resolves_from_another_node(self):
        """Comparte `_bos_choch_df` con `BosExecutor` -- un solo test acá
        alcanza para confirmar que la resolución también aplica a este
        executor, sin duplicar toda la cobertura de `confluence_filter`."""
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        state = ExecutionState(
            tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)}
        )

        result = ChochExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["structure_type"], "CHOCH")


def _bullish_ob_with_wick_mitigation_df() -> pd.DataFrame:
    """Mismo fixture que `pandas_luarix/test_pandas_luarix.py::
    _bullish_ob_with_bos_df` -- Order Block alcista confirmado en la vela
    11 (top=107.0, bottom=100.0), vela 15 agregada con mecha hasta 95
    (perfora el bottom) pero cierre en 101.0 (sigue por encima) -- para que
    `ob_mitigation` "high_low" y "close" difieran."""
    bars = [
        (105, 100), (104, 99), (103, 98), (102, 95),
        (103, 96), (104, 97), (105, 98), (108, 101), (110, 103),
        (109, 102), (108, 101), (107, 100),
        (111, 109), (112, 110), (113, 111),
        (105, 95),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    high = np.array([b[0] for b in bars], dtype=float)
    low = np.array([b[1] for b in bars], dtype=float)
    close = np.array([103.5, 101.5, 100.5, 98.5, 99.5, 100.5, 101.5, 104.5, 106.5, 105.5, 104.5, 103.5, 110.0, 111.0, 112.0, 101.0])
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame(
        {"date": idx, "open": open_, "high": high, "low": low, "close": close, "volume": [1.0] * len(bars)},
        index=idx,
    )


class BullishOrderBlockExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={"lookback": 3, "atr_period": 3})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = BullishOrderBlockExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "order_blocks")

    def test_insufficient_rows_returns_empty_output_not_crash(self):
        """Con el default real de `atr_period` (200) hacen falta 201 filas
        -- un `Execute` sobre pocas velas no debe crashear."""
        node = FakeNode(config={"lookback": 3})
        state = ExecutionState(tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={})

        result = BullishOrderBlockExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_blank_config_falls_back_gracefully_not_crash(self):
        node = FakeNode(config={"lookback": "", "atr_period": "", "high_vol_multiplier": ""})
        state = ExecutionState(tick=None, df=_bos_then_choch_df(), run=FakeRun(), node_outputs={})

        result = BullishOrderBlockExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)

    def test_finds_the_exact_order_block_with_mid(self):
        # `include_mitigated=True` -- este fixture mitiga el OB a propósito
        # (ver `_bullish_ob_with_wick_mitigation_df`), y acá interesa el OB
        # crudo (top/bottom/mid), no si sigue vigente.
        node = FakeNode(config={"lookback": 3, "atr_period": 3, "include_mitigated": True})
        state = ExecutionState(tick=None, df=_bullish_ob_with_wick_mitigation_df(), run=FakeRun(), node_outputs={})

        result = BullishOrderBlockExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        ob = result.output[0]
        self.assertEqual(ob["top"], 107.0)
        self.assertEqual(ob["bottom"], 100.0)
        self.assertEqual(ob["mid"], 103.5)

    def test_ob_mitigation_param_is_read_from_config_not_hardcoded(self):
        df = _bullish_ob_with_wick_mitigation_df()

        node_hl = FakeNode(config={"lookback": 3, "atr_period": 3, "ob_mitigation": "high_low", "include_mitigated": True})
        state_hl = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        high_low = BullishOrderBlockExecutor().execute(node_hl, state_hl).output

        node_close = FakeNode(config={"lookback": 3, "atr_period": 3, "ob_mitigation": "close", "include_mitigated": True})
        state_close = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        close_only = BullishOrderBlockExecutor().execute(node_close, state_close).output

        self.assertTrue(high_low[0]["mitigated"])
        self.assertFalse(close_only[0]["mitigated"])

    def test_confluence_filter_param_is_read_from_config_not_hardcoded(self):
        df = _wick_only_break_df()

        node_off = FakeNode(config={"lookback": 1, "atr_period": 1, "confluence_filter": False})
        state_off = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        without_filter = BullishOrderBlockExecutor().execute(node_off, state_off).output

        node_on = FakeNode(config={"lookback": 1, "atr_period": 1, "confluence_filter": True})
        state_on = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        with_filter = BullishOrderBlockExecutor().execute(node_on, state_on).output

        self.assertEqual(len(without_filter), 1)
        self.assertEqual(with_filter, [])

    def test_lookback_as_expression_resolves_from_another_node(self):
        """`lookback` (y `atr_period`/`high_vol_multiplier`, mismo helper
        `_resolve_template`) ahora es `expression_toggle`."""
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}', "atr_period": 3, "include_mitigated": True},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        state = ExecutionState(
            tick=None, df=_bullish_ob_with_wick_mitigation_df(), run=FakeRun(),
            node_outputs={1: NodeExecutionResult(output=3)},
        )

        result = BullishOrderBlockExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["top"], 107.0)

    def test_confluence_filter_as_expression_resolves_from_another_node(self):
        df = _wick_only_break_df()
        node = FakeNode(
            config={"lookback": 1, "atr_period": 1, "confluence_filter": '{{ $node["flag"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="flag")],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=True)})

        result = BullishOrderBlockExecutor().execute(node, state)

        self.assertEqual(result.output, [])


class BearishOrderBlockExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={"lookback": 3, "atr_period": 3})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = BearishOrderBlockExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "order_blocks")


def _bullish_fvg_df() -> pd.DataFrame:
    """3 velas -- gap alcista clásico: low[2]=110 > high[0]=98, y la vela
    intermedia (1) cierra (105) por encima de high[0] Y por encima de su
    propia apertura (91) -- alcista en sí misma, condición real exigida por
    la referencia (ver el fix en pandas_luarix)."""
    bars = [
        (95.0, 90.0, 98.0, 97.0),
        (91.0, 90.0, 106.0, 105.0),
        (108.0, 110.0, 112.0, 111.0),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    return pd.DataFrame({
        "date": idx,
        "open": [b[0] for b in bars], "low": [b[1] for b in bars],
        "high": [b[2] for b in bars], "close": [b[3] for b in bars],
        "volume": [1.0] * len(bars),
    }, index=idx)


def _wrong_bias_middle_candle_df() -> pd.DataFrame:
    """Mismo fixture que pandas_luarix ---requires_middle_candle_directional_bias
    -- vela intermedia que abre con un gran gap alcista pero cierra por
    debajo de su propia apertura (bajista en sí misma), aunque su cierre
    siga por encima de high[-2]. No debe contar como FVG."""
    bars = [
        (100.0, 95.0, 98.0, 97.0),
        (120.0, 104.0, 121.0, 105.0),
        (106.0, 110.0, 112.0, 111.0),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    return pd.DataFrame({
        "date": idx,
        "open": [b[0] for b in bars], "low": [b[1] for b in bars],
        "high": [b[2] for b in bars], "close": [b[3] for b in bars],
        "volume": [1.0] * len(bars),
    }, index=idx)


class FvgBullishExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = FvgBullishExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "fair_value_gaps")

    def test_blank_config_falls_back_gracefully_not_crash(self):
        node = FakeNode(config={"min_gap_atr_multiple": "", "atr_period": ""})
        state = ExecutionState(tick=None, df=_bullish_fvg_df(), run=FakeRun(), node_outputs={})

        result = FvgBullishExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)

    def test_finds_the_exact_gap(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_bullish_fvg_df(), run=FakeRun(), node_outputs={})

        result = FvgBullishExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["top"], 110.0)
        self.assertEqual(result.output[0]["bottom"], 98.0)
        self.assertEqual(result.output[0]["direction"], 1)

    def test_middle_candle_wrong_bias_is_not_a_gap(self):
        """Regresión del bug real encontrado contra el oráculo LuxAlgo --
        ver el fix en pandas_luarix/_core/fair_value_gaps.py."""
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_wrong_bias_middle_candle_df(), run=FakeRun(), node_outputs={})

        result = FvgBullishExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_min_gap_atr_multiple_param_is_read_from_config_not_hardcoded(self):
        df = _bullish_fvg_df()

        node_permissive = FakeNode(config={"min_gap_atr_multiple": 0.0, "atr_period": 1})
        state_permissive = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        permissive = FvgBullishExecutor().execute(node_permissive, state_permissive).output

        node_strict = FakeNode(config={"min_gap_atr_multiple": 50.0, "atr_period": 1})
        state_strict = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        strict = FvgBullishExecutor().execute(node_strict, state_strict).output

        self.assertEqual(len(permissive), 1)
        self.assertEqual(strict, [])

    def test_min_gap_atr_multiple_as_expression_resolves_from_another_node(self):
        df = _bullish_fvg_df()
        node = FakeNode(
            config={"min_gap_atr_multiple": '{{ $node["g"].json.value }}', "atr_period": 1},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="g")],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=0.0)})

        result = FvgBullishExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)

    def test_include_filled_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"include_filled": '{{ $node["flag"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="flag")],
        )
        state = ExecutionState(
            tick=None, df=_bullish_fvg_df(), run=FakeRun(), node_outputs={1: NodeExecutionResult(output=False)}
        )

        result = FvgBullishExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)


class FvgBearishExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = FvgBearishExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "fair_value_gaps")

    def test_does_not_pick_up_the_bullish_gap(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_bullish_fvg_df(), run=FakeRun(), node_outputs={})

        result = FvgBearishExecutor().execute(node, state)

        self.assertEqual(result.output, [])


def _two_equal_highs_df() -> pd.DataFrame:
    """Mismo fixture (y mismo resultado verificado empíricamente) que
    `pandas_luarix/test_pandas_luarix.py::_two_equal_highs_df` -- dos picos
    aislados (~130) confirmados como equal-high en las posiciones 5 y 15
    (`length=3`, confirmación real en 8 y 18)."""
    n = 25
    rng = np.random.default_rng(3)
    high = 100.0 + rng.normal(0, 0.3, n)
    low = 95.0 + rng.normal(0, 0.3, n)
    close = 97.0 + rng.normal(0, 0.1, n)
    open_ = np.r_[close[0], close[:-1]]
    high[5], close[5], low[5] = 130.0, 129.0, 128.0
    high[15], close[15], low[15] = 130.02, 129.0, 128.0
    idx = pd.date_range("2024-01-01", periods=n, freq="h")
    return pd.DataFrame(
        {"date": idx, "open": open_, "high": high, "low": low, "close": close, "volume": [1.0] * n}, index=idx
    )


class LiquiditySweepExecutorTests(TestCase):
    def test_no_candles_available_returns_empty_output_not_crash(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = LiquiditySweepExecutor().execute(node, state)

        self.assertEqual(result.output, [])
        self.assertEqual(result.context_key, "liquidity_sweeps")

    def test_blank_config_falls_back_gracefully_not_crash(self):
        node = FakeNode(config={"lookback": "", "atr_period": "", "max_confirmation_bars": ""})
        df = _two_equal_highs_df()
        df.loc[df.index[20], ["high", "close"]] = [131.0, 128.0]
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = LiquiditySweepExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)

    def test_levels_param_is_read_from_config_not_hardcoded(self):
        """Los dos picos aislados del fixture confirman como swing-high Y
        como equal-high a la vez (son picos genuinos de cualquier forma) --
        lo que prueba que `levels` REALMENTE viene de config es que el
        `swept_level_type` reportado cambia según el valor, no que uno
        encuentre algo y el otro no."""
        df = _two_equal_highs_df()
        df.loc[df.index[20], ["high", "close"]] = [131.0, 128.0]

        node_swings = FakeNode(config={"lookback": 3, "levels": "swings", "max_confirmation_bars": 10})
        state_swings = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        swings_only = LiquiditySweepExecutor().execute(node_swings, state_swings).output

        node_equal = FakeNode(config={
            "lookback": 3, "levels": "equal_high_low", "method": "pct_range",
            "tolerance_pct": 0.3, "max_confirmation_bars": 10,
        })
        state_equal = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})
        equal_levels = LiquiditySweepExecutor().execute(node_equal, state_equal).output

        self.assertTrue(all(r["swept_level_type"] == "swing_high" for r in swings_only))
        self.assertEqual(len(equal_levels), 1)
        self.assertEqual(equal_levels[0]["swept_level_type"], "equal_high")
        self.assertEqual(equal_levels[0]["direction"], -1)

    def test_no_lookahead_regression_for_price_proximity_equal_levels(self):
        """Regresión del bug real encontrado: un sweep ANTES de la
        confirmación real del nivel no debe reportarse -- ver el fix
        equivalente en pandas_luarix."""
        df = _two_equal_highs_df()
        # Vela 17 -- ANTES de la confirmación real (18) del segundo pico.
        df.loc[df.index[17], ["high", "close"]] = [131.0, 128.0]
        node = FakeNode(config={
            "lookback": 3, "levels": "equal_high_low", "method": "pct_range",
            "tolerance_pct": 0.3, "max_confirmation_bars": 10,
        })
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = LiquiditySweepExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_lookback_as_expression_resolves_from_another_node(self):
        """`lookback` (y el resto de los `number` de este nodo) ahora es
        `expression_toggle` -- un token `{{ $node[...] }}` puede traer el
        valor desde otro nodo."""
        df = _two_equal_highs_df()
        df.loc[df.index[20], ["high", "close"]] = [131.0, 128.0]
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}', "max_confirmation_bars": 10},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = LiquiditySweepExecutor().execute(node, state)

        self.assertTrue(all(r["swept_level_type"] == "swing_high" for r in result.output))

    def test_max_age_bars_as_expression_resolves_from_another_node(self):
        """Cubre `recent_cutoff`'s nuevo parámetro `state` (usado internamente
        por este executor para resolver `max_age_bars`)."""
        df = _two_equal_highs_df()
        df.loc[df.index[20], ["high", "close"]] = [131.0, 128.0]
        node = FakeNode(
            config={
                "lookback": 3, "max_confirmation_bars": 10,
                "max_age_bars": '{{ $node["age"].json.value }}',
            },
            incoming_edges=[FakeEdge(source_node_id=1, client_id="age")],
        )
        state2 = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=0)})

        result = LiquiditySweepExecutor().execute(node, state2)  # must not raise

        self.assertIsInstance(result.output, list)
