from unittest import TestCase

import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401  (registra el accessor df.smc)

from workflows.execution.nodes.market_structure import (
    HhExecutor,
    LlExecutor,
    StructureTrendExecutor,
    _filter_by_swing_classification,
)
from workflows.execution.types import ExecutionState
from workflows.tests._fakes import FakeNode, FakeRun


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


class StructureTrendExecutorTests(TestCase):
    def test_reports_last_bos_choch_event_direction(self):
        node = FakeNode(config={})
        state = ExecutionState(tick=None, df=_synthetic_random_walk_df(), run=FakeRun(), node_outputs={})

        result = StructureTrendExecutor().execute(node, state)

        self.assertIn(result.output["direction"], ("bullish", "bearish"))
        self.assertIn(result.output["structure_type"], ("BOS", "CHOCH"))
        self.assertIsNotNone(result.output["time"])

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
