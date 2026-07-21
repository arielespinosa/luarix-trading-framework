from unittest import TestCase

import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401  (registra el accessor df.smc)

from workflows.execution.nodes.zones import DemandZoneExecutor
from workflows.execution.types import ExecutionState
from workflows.tests._fakes import FakeEdge, FakeNode, FakeRun


def _synthetic_df(n: int = 150) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    steps = rng.normal(0, 1.2, n).cumsum()
    closes = 100 + steps
    highs = closes + rng.uniform(0.2, 1.0, n)
    lows = closes - rng.uniform(0.2, 1.0, n)
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {"date": dates, "open": closes, "high": highs, "low": lows, "close": closes, "volume": [1] * n}
    ).set_index("date", drop=False)


class DemandZoneExecutorTests(TestCase):
    def test_no_connected_origin_returns_empty(self):
        node = FakeNode(config={}, incoming_edges=[])
        state = ExecutionState(tick=None, df=_synthetic_df(), run=FakeRun(), node_outputs={})

        result = DemandZoneExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_connected_non_subnode_is_ignored(self):
        # An "origin" edge from a STANDARD (non-subnode) node must not be
        # treated as a valid origin -- mirrors how a stray edge into a
        # subnode-only slot should be a no-op, not a crash.
        edge = FakeEdge(source_node_id=1, client_id="x", target_port="origin", type_id="bullish-ob", node_kind="standard")
        node = FakeNode(config={}, incoming_edges=[edge])
        state = ExecutionState(tick=None, df=_synthetic_df(), run=FakeRun(), node_outputs={})

        result = DemandZoneExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_unrecognized_origin_subnode_type_returns_empty(self):
        edge = FakeEdge(
            source_node_id=1, client_id="x", target_port="origin",
            type_id="demand-zone-origin-order-block", node_kind="subnode",
        )
        node = FakeNode(config={}, incoming_edges=[edge])
        state = ExecutionState(tick=None, df=_synthetic_df(), run=FakeRun(), node_outputs={})

        result = DemandZoneExecutor().execute(node, state)

        self.assertEqual(result.output, [])

    def test_connected_fractal_origin_computes_real_zone(self):
        edge = FakeEdge(
            source_node_id=1, client_id="origin", target_port="origin",
            type_id="demand-zone-origin-fractal", node_kind="subnode",
            config={"length": 5, "side": "support", "offsetPercent": 1.0},
        )
        node = FakeNode(config={}, incoming_edges=[edge])
        state = ExecutionState(tick=None, df=_synthetic_df(), run=FakeRun(), node_outputs={})

        result = DemandZoneExecutor().execute(node, state)

        self.assertIsInstance(result.output, list)
        for row in result.output:
            self.assertIn("top", row)
            self.assertIn("bottom", row)
            self.assertEqual(row["direction"], 1)  # support side => bullish/demand
            self.assertLessEqual(row["bottom"], row["top"])

    def test_ignores_edges_on_other_ports(self):
        # An edge on the "in" port (candles) must never be mistaken for the
        # "origin" slot's connection.
        edge = FakeEdge(source_node_id=1, client_id="candles-src", target_port="in", type_id="on-candle")
        node = FakeNode(config={}, incoming_edges=[edge])
        state = ExecutionState(tick=None, df=_synthetic_df(), run=FakeRun(), node_outputs={})

        result = DemandZoneExecutor().execute(node, state)

        self.assertEqual(result.output, [])
