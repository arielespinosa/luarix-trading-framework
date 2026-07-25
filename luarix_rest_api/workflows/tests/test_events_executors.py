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


class OnCandleExecutorValidateTests(TestCase):
    """3M/6M/12M (`marketdata/synthetic_timeframes.py`) solo se sirven para
    lecturas (Get Candles/backtest/chart) -- ningún feed en vivo puede
    disparar su "cierre", así que un On Candle configurado con una de estas
    debe fallar `compile_strategy`'s validación, no desplegar en silencio y
    nunca disparar."""

    def test_rejects_synthetic_timeframe(self):
        node = MagicMock()
        node.config = {"timeframe": "6M"}
        errors = OnCandleExecutor().validate(node, MagicMock())
        self.assertEqual(len(errors), 1)
        self.assertIn("6M", errors[0])

    def test_accepts_real_timeframe(self):
        node = MagicMock()
        node.config = {"timeframe": "4h"}
        self.assertEqual(OnCandleExecutor().validate(node, MagicMock()), [])

    def test_blank_timeframe_is_not_rejected(self):
        node = MagicMock()
        node.config = {}
        self.assertEqual(OnCandleExecutor().validate(node, MagicMock()), [])
