import datetime as dt
from unittest import TestCase
from unittest.mock import MagicMock

from app.core.models.market import Candle
from workflows.execution.nodes.events import OnCandleExecutor
from workflows.execution.types import ExecutionState


class OnCandleExecutorTests(TestCase):
    """The frontend chart/indicator sparklines (`lib/run-store.ts`) now reuse
    this executor's output as their ONLY source of real candle data (no more
    independent Yahoo Finance fetch, see the plan) -- it must be a lossless
    passthrough of the resolved tick, not just symbol/open_time/close."""

    def test_output_includes_full_ohlcv(self):
        tick = Candle(
            symbol="BTCUSDT",
            timeframe="4h",
            open_time=dt.datetime(2024, 1, 15, tzinfo=dt.timezone.utc),
            open=42500.0,
            high=42800.0,
            low=42300.0,
            close=42565.99,
            volume=1234.5,
        )
        state = ExecutionState(tick=tick, df=MagicMock(), run=MagicMock())

        result = OnCandleExecutor().execute(MagicMock(), state)

        self.assertEqual(
            result.output,
            {
                "symbol": "BTCUSDT",
                "timeframe": "4h",
                "open_time": "2024-01-15T00:00:00+00:00",
                "open": 42500.0,
                "high": 42800.0,
                "low": 42300.0,
                "close": 42565.99,
                "volume": 1234.5,
            },
        )
