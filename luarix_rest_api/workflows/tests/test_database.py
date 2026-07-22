from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from workflows.execution.nodes._shared import resolve_data_provider
from workflows.execution.nodes.database import GetCandlesExecutor, SaveCandleExecutor
from workflows.execution.types import ExecutionState
from workflows.tests._fakes import FakeNode


class _FakeBrokerAccount:
    def __init__(self, broker_id):
        self.broker_id = broker_id


class _FakeGraph:
    def __init__(self, data_broker_account=None):
        self.data_broker_account = data_broker_account


class _FakeBacktestRunsQuerySet:
    def __init__(self, items):
        self._items = items

    def first(self):
        return self._items[0] if self._items else None


class _FakeBacktestRun:
    def __init__(self, data_source_account):
        self.data_source_account = data_source_account


class _FakeRun:
    def __init__(self, graph=None, backtest_runs=None):
        self.graph = graph if graph is not None else _FakeGraph()
        self.backtest_runs = _FakeBacktestRunsQuerySet(backtest_runs or [])


class _FakeTick:
    def __init__(self, symbol="BTCUSDT", timeframe="1h"):
        self.symbol = symbol
        self.timeframe = timeframe
        self.open_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
        self.close_time = datetime(2024, 1, 1, 1, tzinfo=timezone.utc)
        self.open = 1.0
        self.high = 2.0
        self.low = 0.5
        self.close = 1.5
        self.volume = 100.0


def _state(run=None, tick=None):
    return ExecutionState(tick=tick or _FakeTick(), df=None, run=run or _FakeRun(), node_outputs={})


def _sample_history_df():
    return pd.DataFrame([
        {"time": pd.Timestamp("2024-01-01"), "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 100,
         "close_time": pd.Timestamp("2024-01-01T01:00:00")},
    ]).rename(columns={"time": "date"})


class ResolveDataProviderTests(TestCase):
    def test_prefers_non_paper_backtest_data_source(self):
        backtest_run = _FakeBacktestRun(_FakeBrokerAccount("BINANCE"))
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BITUNIX")), backtest_runs=[backtest_run])
        self.assertEqual(resolve_data_provider(_state(run=run)), "binance")

    def test_falls_back_to_graph_data_broker_account(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BITUNIX")))
        self.assertEqual(resolve_data_provider(_state(run=run)), "bitunix")

    def test_paper_backtest_source_falls_back_to_graph_account(self):
        backtest_run = _FakeBacktestRun(_FakeBrokerAccount("PAPER"))
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")), backtest_runs=[backtest_run])
        self.assertEqual(resolve_data_provider(_state(run=run)), "binance")

    def test_none_when_neither_resolvable(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=None))
        self.assertIsNone(resolve_data_provider(_state(run=run)))


class SaveCandleExecutorTests(TestCase):
    def test_success_with_resolved_provider(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.ensure_partition_exists") as mock_ensure, \
             patch("workflows.execution.nodes.database._bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "BTCUSDT")
        self.assertEqual(result.output["provider"], "binance")
        mock_ensure.assert_called_once_with("binance", "BTCUSDT")
        mock_upsert.assert_called_once()

    def test_error_when_no_provider_resolvable(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=None))
        with patch("workflows.execution.nodes.database._bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "error")
        self.assertIn("data broker account", result.output["message"])
        mock_upsert.assert_not_called()

    def test_error_when_upsert_raises(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.ensure_partition_exists"), \
             patch("workflows.execution.nodes.database._bulk_upsert_candles", side_effect=RuntimeError("db is down")):
            result = SaveCandleExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "error")
        self.assertEqual(result.output["message"], "db is down")


class GetCandlesExecutorTests(TestCase):
    def test_success_returns_candles_from_history(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(len(result.output["candles"]), 1)
        self.assertEqual(result.output["candles"][0]["close"], 1.5)
        mock_history.assert_called_once()

    def test_defaults_timeframe_to_tick_when_config_blank(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(FakeNode(config={}), _state(run=run, tick=_FakeTick(timeframe="4h")))

        args, kwargs = mock_history.call_args
        timeframe_used = args[1] if len(args) > 1 else kwargs.get("timeframe")
        self.assertEqual(timeframe_used, "4h")

    def test_respects_configured_limit(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(FakeNode(config={"limit": 50}), _state(run=run))

        self.assertEqual(mock_history.call_args.kwargs.get("limit"), 50)

    def test_error_when_history_read_raises(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", side_effect=RuntimeError("query failed")):
            result = GetCandlesExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "error")
        self.assertEqual(result.output["message"], "query failed")
        self.assertEqual(result.output["candles"], [])
