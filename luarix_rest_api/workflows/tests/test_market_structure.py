from unittest import TestCase

import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401  (registra el accessor df.smc)

from workflows.execution.nodes.market_structure import (
    ConsolidationExecutor,
    ExpansionExecutor,
    HhExecutor,
    HlExecutor,
    LhExecutor,
    LlExecutor,
    StructureTrendExecutor,
    _filter_by_swing_classification,
)
from workflows.execution.nodes.smc import SwingHighExecutor, SwingLowExecutor
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, FakeRun


def _double_top_df() -> pd.DataFrame:
    """Fixture verificado A MANO -- copiado de
    `pandas_luarix/tests/builders.py::double_top()` (mismo repo, mismo motor
    `find_pivots`/`compute_leg`), NO reimplementado a ciegas. `length=3`.

    Anatomía (posiciones 0-based):
      bar 3  low  95    -> pivot LOW,  confirmado en bar 6
      bar 8  high 110   -> pivot HIGH, confirmado en bar 11  (top 1)
      bar 13 low  97    -> pivot LOW,  confirmado en bar 16  (valle, MÁS ALTO que 95)
      bar 18 high 109.95-> pivot HIGH, confirmado en bar 21  (top 2, MÁS BAJO que 110)
      bars 22-23 cola limpia, ningún close cruza ningún nivel -> cero BOS/CHOCH.

    Con esto: swing-high debe devolver EXACTAMENTE 2 filas (niveles 110.0 y
    109.95, en las posiciones de CONFIRMACIÓN 11 y 21); swing-low EXACTAMENTE
    2 filas (95.0 y 97.0, confirmadas en 6 y 16). Ninguna está mitigada (n
    ingún close cruza 110/109.95/95/97 después de su confirmación)."""
    bars = [
        (105, 100), (104, 99), (103, 98),
        (102, 95),
        (103, 96), (104, 97), (105, 98),
        (108, 101),
        (110, 103),
        (109, 102), (108, 101), (107, 100),
        (106, 99),
        (105, 97),
        (106, 98), (107, 99), (108, 100),
        (109, 102),
        (109.95, 103),
        (109, 102), (108, 101), (107, 100),
        (106, 99), (105, 98),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    high = np.array([b[0] for b in bars], dtype=float)
    low = np.array([b[1] for b in bars], dtype=float)
    close = (high + low) / 2.0
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame(
        {"date": idx, "open": open_, "high": high, "low": low, "close": close, "volume": [1.0] * len(bars)},
        index=idx,
    )
    return df


def _double_top_extended_with_a_genuine_third_higher_high() -> pd.DataFrame:
    """`_double_top_df()` + una tercera pierna: un nuevo pivot low (más bajo
    que el valle anterior) seguido de un nuevo pivot high por ENCIMA de 110
    -- mismo motivo (una sola vela-pico rodeada de 3 velas más bajas a cada
    lado, igual patrón que las dos piernas ya verificadas del fixture base)
    para que HH tenga un caso POSITIVO real que confirmar, no solo
    exclusiones."""
    base = _double_top_df()
    extra_bars = [
        (104, 90),
        (105, 91), (106, 92), (107, 93),
        (110, 95),
        (115, 105),
        (114, 104), (113, 103), (112, 102),
    ]
    idx = pd.date_range(base.index[-1] + pd.Timedelta(hours=1), periods=len(extra_bars), freq="h")
    high = np.array([b[0] for b in extra_bars], dtype=float)
    low = np.array([b[1] for b in extra_bars], dtype=float)
    close = (high + low) / 2.0
    open_ = np.r_[base["close"].iloc[-1], close[:-1]]
    extra = pd.DataFrame(
        {"date": idx, "open": open_, "high": high, "low": low, "close": close, "volume": [1.0] * len(extra_bars)},
        index=idx,
    )
    return pd.concat([base, extra])


def _synthetic_random_walk_df(n: int = 150) -> pd.DataFrame:
    """Seeded random walk, long enough (>= 101 rows) to satisfy
    `.smc.bos_choch()`'s default `length=50` requirement without raising,
    and with genuine swing highs/lows/structure events (verified directly
    against the real `pandas_luarix` engine: 7 raw swing highs, 1 raw swing
    low, 1 BOS/CHOCH event at this seed) -- exact HH/LL classification
    counts aren't asserted here since the real engine's mitigation rules are
    intricate enough that shape/invariant checks (below) are more reliable
    than hand-derived exact values."""
    rng = np.random.default_rng(42)
    steps = rng.normal(0, 1.2, n).cumsum()
    closes = 100 + steps
    highs = closes + rng.uniform(0.2, 1.0, n)
    lows = closes - rng.uniform(0.2, 1.0, n)
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    df = pd.DataFrame(
        {"date": dates, "open": closes, "high": highs, "low": lows, "close": closes,
         "volume": [1] * n}
    )
    return df.set_index("date", drop=False)


class FilterBySwingClassificationTests(TestCase):
    def test_first_row_always_excluded_no_previous_to_compare(self):
        df = pd.DataFrame({"high": [100, 105, 95]})
        result = _filter_by_swing_classification(df, "high", higher=True)
        self.assertEqual(list(result.index), [1])  # row 0 excluded, row 2 not higher than row 1

    def test_higher_high_keeps_only_strictly_increasing_rows(self):
        df = pd.DataFrame({"high": [100, 110, 105, 120]})
        result = _filter_by_swing_classification(df, "high", higher=True)
        self.assertEqual(list(result.index), [1, 3])  # 110>100, 105 not >110, 120>105

    def test_lower_low_keeps_only_strictly_decreasing_rows(self):
        df = pd.DataFrame({"low": [98, 88, 92, 80]})
        result = _filter_by_swing_classification(df, "low", higher=False)
        self.assertEqual(list(result.index), [1, 3])  # 88<98, 92 not <88, 80<92

    def test_equal_level_is_not_higher_or_lower(self):
        df = pd.DataFrame({"high": [100, 100, 100]})
        result = _filter_by_swing_classification(df, "high", higher=True)
        self.assertTrue(result.empty)

    def test_empty_df_returns_empty(self):
        df = pd.DataFrame({"high": []})
        result = _filter_by_swing_classification(df, "high", higher=True)
        self.assertTrue(result.empty)


class SwingHighExecutorTests(TestCase):
    """Verificación matemática EXACTA (no solo forma/invariantes) contra
    `_double_top_df()` -- valores esperados ya verificados a mano en
    `pandas_luarix/tests/builders.py::double_top()` (mismo motor
    `find_pivots`/`compute_leg`), re-verificados empíricamente contra el
    motor real antes de escribir estas aserciones."""

    def test_exact_pivot_levels_and_positions(self):
        node = FakeNode(config={"lookback": 3})
        df = _double_top_df()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = SwingHighExecutor().execute(node, state)

        self.assertEqual([row["high"] for row in result.output], [110.0, 109.95])
        self.assertEqual([row["mitigated"] for row in result.output], [False, False])
        positions = [df.index.get_loc(pd.Timestamp(row["date"])) for row in result.output]
        self.assertEqual(positions, [8, 18])  # posiciones de origen del pivote, ver docstring del fixture

    def test_a_later_higher_high_mitigates_an_earlier_unbroken_pivot(self):
        """Hallazgo verificado durante esta revisión: la mitigación depende
        de TODO el cierre posterior disponible, no solo de la ventana de
        confirmación -- extender la serie con un tercer pivote más alto
        mitiga (excluye por default) el segundo, porque el precio cerró de
        vuelta por encima de su nivel más adelante. No es un bug, es
        exactamente lo que "mitigado" debe significar."""
        node = FakeNode(config={"lookback": 3})
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = SwingHighExecutor().execute(node, state)

        # 109.95 (el segundo top) queda afuera -- mitigado por el cierre que
        # más adelante supera su nivel camino al tercer pivote (115.0).
        self.assertEqual([row["high"] for row in result.output], [110.0, 115.0])

    def test_blank_lookback_falls_back_to_default_instead_of_crashing(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = SwingHighExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_lookback_as_expression_resolves_from_another_node(self):
        """`lookback` ahora es `expression_toggle` -- un token
        `{{ $node[...] }}` puede traer el valor desde otro nodo."""
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        df = _double_top_df()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = SwingHighExecutor().execute(node, state)

        self.assertEqual([row["high"] for row in result.output], [110.0, 109.95])

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        """`resolve_df` devuelve `None` en un "Execute" standalone sin ningún
        trigger/candle-source conectado -- antes crasheaba con
        `AttributeError: 'NoneType' object has no attribute 'smc'`."""
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = SwingHighExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        """La librería exige `length*2+1` filas (`require_min_rows`) -- antes
        esa `ValueError` subía sin capturar y cortaba el resto de la pasada."""
        node = FakeNode(config={"lookback": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = SwingHighExecutor().execute(node, state)

        self.assertEqual(result.output, [])


class SwingLowExecutorTests(TestCase):
    def test_exact_pivot_levels_and_positions(self):
        node = FakeNode(config={"lookback": 3})
        df = _double_top_df()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = SwingLowExecutor().execute(node, state)

        self.assertEqual([row["low"] for row in result.output], [95.0, 97.0])
        self.assertEqual([row["mitigated"] for row in result.output], [False, False])
        positions = [df.index.get_loc(pd.Timestamp(row["date"])) for row in result.output]
        self.assertEqual(positions, [3, 13])

    def test_blank_lookback_falls_back_to_default_instead_of_crashing(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = SwingLowExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_lookback_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        df = _double_top_df()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = SwingLowExecutor().execute(node, state)

        self.assertEqual([row["low"] for row in result.output], [95.0, 97.0])

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = SwingLowExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = SwingLowExecutor().execute(node, state)

        self.assertEqual(result.output, [])


class HhExecutorTests(TestCase):
    def test_reads_lookback_and_returns_only_unmitigated_higher_highs(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = HhExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)
        for row in result.output:
            self.assertIn("high", row)
            self.assertFalse(row["mitigated"])
        highs = [row["high"] for row in result.output]
        self.assertEqual(highs, sorted(highs))  # each kept row is higher than the previous

    def test_default_lookback_when_config_missing(self):
        node = FakeNode(config={})  # no "lookback" key at all
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = HhExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_exact_positive_classification_against_a_genuine_higher_high(self):
        """Caso positivo real (no solo exclusiones): con tres swing highs
        confirmados (110.0, 109.95 -- mitigado y excluido de origen por
        `.smc.swing_high`--, 115.0), el único candidato que le queda a HH es
        [110.0, 115.0] -- el primero se excluye por no tener un anterior con
        qué compararse, el segundo SÍ es una higher high real (115 > 110)."""
        node = FakeNode(config={"lookback": 3})
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = HhExecutor().execute(node, state)

        self.assertEqual([row["high"] for row in result.output], [115.0])

    def test_blank_lookback_falls_back_to_default_instead_of_crashing(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = HhExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_lookback_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = HhExecutor().execute(node, state)

        self.assertEqual([row["high"] for row in result.output], [115.0])

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = HhExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = HhExecutor().execute(node, state)

        self.assertEqual(result.output, [])


class LlExecutorTests(TestCase):
    def test_reads_lookback_and_returns_only_unmitigated_lower_lows(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = LlExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)
        for row in result.output:
            self.assertIn("low", row)
            self.assertFalse(row["mitigated"])
        lows = [row["low"] for row in result.output]
        self.assertEqual(lows, sorted(lows, reverse=True))  # each kept row is lower than the previous

    def test_exact_positive_classification_against_a_genuine_lower_low(self):
        """Simétrico al de HH: de [95.0, 97.0, 90.0], el primero se excluye
        (sin anterior), 97.0 no es lower que 95.0 (se excluye), y 90.0 SÍ es
        una lower low real (90 < 97)."""
        node = FakeNode(config={"lookback": 3})
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = LlExecutor().execute(node, state)

        self.assertEqual([row["low"] for row in result.output], [90.0])

    def test_blank_lookback_falls_back_to_default_instead_of_crashing(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = LlExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_lookback_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = LlExecutor().execute(node, state)

        self.assertEqual([row["low"] for row in result.output], [90.0])

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = LlExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = LlExecutor().execute(node, state)

        self.assertEqual(result.output, [])


class HlExecutorTests(TestCase):
    """HL activado en esta revisión -- mismo mirror que HH/LL, cero código
    algorítmico nuevo."""

    def test_exact_positive_classification_against_a_genuine_higher_low(self):
        """De los swing lows [95.0, 97.0, 90.0]: el primero se excluye (sin
        anterior), 97.0 SÍ es un higher low real (97 > 95) -- se incluye;
        90.0 no es higher que 97.0 -- se excluye."""
        node = FakeNode(config={"lookback": 3})
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = HlExecutor().execute(node, state)

        self.assertEqual([row["low"] for row in result.output], [97.0])

    def test_blank_lookback_falls_back_to_default_instead_of_crashing(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = HlExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_lookback_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        df = _double_top_extended_with_a_genuine_third_higher_high()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = HlExecutor().execute(node, state)

        self.assertEqual([row["low"] for row in result.output], [97.0])

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = HlExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = HlExecutor().execute(node, state)

        self.assertEqual(result.output, [])


class LhExecutorTests(TestCase):
    """LH activado en esta revisión -- mismo mirror que HH/LL, cero código
    algorítmico nuevo."""

    def test_exact_positive_classification_against_a_genuine_lower_high(self):
        """De los swing highs [110.0, 109.95] (fixture base, sin mitigar):
        el primero se excluye (sin anterior), 109.95 SÍ es un lower high
        real (109.95 < 110.0) -- se incluye."""
        node = FakeNode(config={"lookback": 3})
        df = _double_top_df()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={})

        result = LhExecutor().execute(node, state)

        self.assertEqual([row["high"] for row in result.output], [109.95])

    def test_blank_lookback_falls_back_to_default_instead_of_crashing(self):
        node = FakeNode(config={"lookback": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = LhExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_lookback_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"lookback": '{{ $node["lb"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lb")],
        )
        df = _double_top_df()
        state = ExecutionState(tick=None, df=df, run=FakeRun(), node_outputs={1: NodeExecutionResult(output=3)})

        result = LhExecutor().execute(node, state)

        self.assertEqual([row["high"] for row in result.output], [109.95])

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 5})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = LhExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"lookback": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = LhExecutor().execute(node, state)

        self.assertEqual(result.output, [])


def _bullish_bos_breakout_df() -> pd.DataFrame:
    """`length=3`: pivot high 110.0 confirmado en bar 11 (mismas 3 primeras
    piernas que `_double_top_df()`, cortado antes del segundo tope), luego
    el cierre del bar 12 cruza de 103.5 a 110.0 -- `103.5 < 110 <= 110` --
    confirmado empíricamente contra el motor real: exactamente UN evento,
    BOS (no CHOCH, es la primera estructura de la serie), direction=1."""
    bars = [
        (105, 100), (104, 99), (103, 98), (102, 95),
        (103, 96), (104, 97), (105, 98), (108, 101), (110, 103),
        (109, 102), (108, 101), (107, 100),
        (111, 109), (112, 110), (113, 111),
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


class StructureTrendExecutorTests(TestCase):
    def test_reports_last_bos_choch_event_direction(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = StructureTrendExecutor().execute(node, state)

        self.assertIn(result.output["direction"], ("bullish", "bearish"))
        self.assertIn(result.output["structure_type"], ("BOS", "CHOCH"))
        self.assertIsNotNone(result.output["time"])

    def test_exact_bos_direction_on_a_hand_verified_breakout(self):
        """Verificación matemática exacta (no solo forma): un cierre que
        cruza por primera vez un pivote alto confirmado debe reportar BOS
        (no CHOCH -- no hay tendencia previa que "cambiar") con
        direction=bullish."""
        node = FakeNode(config={"length": 3})
        state = ExecutionState(tick=None, df=_bullish_bos_breakout_df(), run=FakeRun(), node_outputs={})

        result = StructureTrendExecutor().execute(node, state)

        self.assertEqual(result.output["direction"], "bullish")
        self.assertEqual(result.output["structure_type"], "BOS")

    def test_flat_price_with_no_structure_events_reports_ranging(self):
        # `.smc.bos_choch()` needs >= length*2+1 rows (default length=50) to
        # run at all -- a too-short/empty df raises `ValueError` rather than
        # returning empty, so "no events" is tested with a long FLAT series
        # instead (enough rows, but nothing ever breaks structure).
        n = 101
        dates = pd.date_range("2024-01-01", periods=n, freq="D")
        flat_df = pd.DataFrame(
            {"date": dates, "open": [100.0] * n, "high": [100.0] * n, "low": [100.0] * n,
             "close": [100.0] * n, "volume": [1] * n}
        ).set_index("date", drop=False)
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=flat_df, run=FakeRun(), node_outputs={})

        result = StructureTrendExecutor().execute(node, state)

        self.assertEqual(result.output, {"direction": "ranging", "structure_type": None, "time": None})

    def test_no_data_available_reports_ranging_instead_of_crashing(self):
        """`resolve_df` devuelve `None` en un "Execute" standalone sin ningún
        trigger/candle-source conectado -- antes crasheaba con
        `AttributeError: 'NoneType' object has no attribute 'smc'`."""
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = StructureTrendExecutor().execute(node, state)

        self.assertEqual(result.output, {"direction": "ranging", "structure_type": None, "time": None})

    def test_insufficient_rows_reports_ranging_instead_of_crashing(self):
        """La librería exige `length*2+1` filas -- antes esa `ValueError`
        subía sin capturar y cortaba el resto de la pasada."""
        node = FakeNode(config={"length": 50})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = StructureTrendExecutor().execute(node, state)

        self.assertEqual(result.output, {"direction": "ranging", "structure_type": None, "time": None})

    def test_custom_length_param_is_actually_used(self):
        """Antes este nodo no tenía NINGÚN param -- verificar que `length`
        realmente cambia qué eventos se detectan, no solo que no crashea."""
        node_length_3 = FakeNode(config={"length": 3})
        node_length_50 = FakeNode(config={"length": 50})
        state1 = ExecutionState(tick=None, df=_bullish_bos_breakout_df(), run=FakeRun(), node_outputs={})
        state2 = ExecutionState(tick=None, df=_bullish_bos_breakout_df(), run=FakeRun(), node_outputs={})

        result_short = StructureTrendExecutor().execute(node_length_3, state1)
        result_long = StructureTrendExecutor().execute(node_length_50, state2)

        # length=3 detecta el BOS real (la serie tiene 15 filas); length=50
        # ni siquiera tiene las filas mínimas para intentarlo -- cae a "ranging".
        self.assertEqual(result_short.output["structure_type"], "BOS")
        self.assertEqual(result_long.output, {"direction": "ranging", "structure_type": None, "time": None})

    def test_length_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"length": '{{ $node["len"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="len")],
        )
        state = ExecutionState(
            tick=None, df=_bullish_bos_breakout_df(), run=FakeRun(),
            node_outputs={1: NodeExecutionResult(output=3)},
        )

        result = StructureTrendExecutor().execute(node, state)

        self.assertEqual(result.output["structure_type"], "BOS")


def _tight_then_spike_df() -> pd.DataFrame:
    """Idéntico al fixture ya verificado en `pandas_luarix/test_pandas_luarix.py`
    -- 10 velas de rango angosto (2 puntos), una vela de rango enorme (60
    puntos), y 2 velas angostas más. Con `atr_period=5`: ATR se estabiliza
    en 2.0 durante el tramo angosto y salta a >10 en la vela del pico."""
    bars = [
        (101, 99), (101, 99), (101, 99), (101, 99), (101, 99),
        (101, 99), (101, 99), (101, 99), (101, 99), (101, 99),
        (130, 70),
        (101, 99), (101, 99),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    high = np.array([b[0] for b in bars], dtype=float)
    low = np.array([b[1] for b in bars], dtype=float)
    close = (high + low) / 2.0
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame(
        {"date": idx, "open": open_, "high": high, "low": low, "close": close}, index=idx
    )


class ExpansionExecutorTests(TestCase):
    """`expansion` activado en esta revisión -- diseño matemático propio
    (reusa el ATR de Wilder ya implementado), aprobado explícitamente antes
    de implementar. Verificado a fondo también en `pandas_luarix`'s propia
    suite; acá solo se confirma el wiring del executor (params, guardas)."""

    def test_exact_spike_bar_detected(self):
        node = FakeNode(config={"atr_period": 5, "multiplier": 2.0})
        state = ExecutionState(tick=None, df=_tight_then_spike_df(), run=FakeRun(), node_outputs={})

        result = ExpansionExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["high"], 130.0)

    def test_blank_params_fall_back_to_defaults_instead_of_crashing(self):
        node = FakeNode(config={"atr_period": "", "multiplier": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(n=250), run=FakeRun(), node_outputs={})

        result = ExpansionExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = ExpansionExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"atr_period": 200})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = ExpansionExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_atr_period_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"atr_period": '{{ $node["p"].json.value }}', "multiplier": 2.0},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="p")],
        )
        state = ExecutionState(
            tick=None, df=_tight_then_spike_df(), run=FakeRun(), node_outputs={1: NodeExecutionResult(output=5)}
        )

        result = ExpansionExecutor().execute(node, state)

        self.assertEqual(len(result.output), 1)
        self.assertEqual(result.output[0]["high"], 130.0)


class ConsolidationExecutorTests(TestCase):
    """`consolidation` activado en esta revisión -- concepto complementario
    de `expansion`, mismo ATR."""

    def test_exact_tight_window_detected(self):
        node = FakeNode(config={"window": 5, "atr_period": 5, "multiplier": 1.0})
        state = ExecutionState(tick=None, df=_tight_then_spike_df(), run=FakeRun(), node_outputs={})

        result = ConsolidationExecutor().execute(node, state)

        self.assertEqual(len(result.output), 6)  # posiciones 4-9, ver el fixture

    def test_blank_params_fall_back_to_defaults_instead_of_crashing(self):
        node = FakeNode(config={"window": "", "atr_period": "", "multiplier": ""})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(n=250), run=FakeRun(), node_outputs={})

        result = ConsolidationExecutor().execute(node, state)  # must not raise

        self.assertIsInstance(result.output, list)

    def test_no_data_available_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs={})

        result = ConsolidationExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_insufficient_rows_returns_empty_list_instead_of_crashing(self):
        node = FakeNode(config={"window": 10, "atr_period": 200})
        short_df = _synthetic_random_walk_df(n=20)
        state = ExecutionState(tick=None, df=short_df, run=FakeRun(), node_outputs={})

        result = ConsolidationExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_window_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={"window": '{{ $node["w"].json.value }}', "atr_period": 5, "multiplier": 1.0},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="w")],
        )
        state = ExecutionState(
            tick=None, df=_tight_then_spike_df(), run=FakeRun(), node_outputs={1: NodeExecutionResult(output=5)}
        )

        result = ConsolidationExecutor().execute(node, state)

        self.assertEqual(len(result.output), 6)  # mismo resultado que test_exact_tight_window_detected
