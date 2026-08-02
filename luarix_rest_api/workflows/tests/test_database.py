from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from workflows.execution.nodes._shared import resolve_data_provider
from workflows.execution.nodes.database import GetCandlesExecutor, SaveCandleExecutor
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.models import WorkflowRunMode
from workflows.tests._fakes import FakeEdge, FakeNode

UTC = timezone.utc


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
    def __init__(self, graph=None, backtest_runs=None, run_mode=WorkflowRunMode.ON_CANDLE):
        self.graph = graph if graph is not None else _FakeGraph()
        self.backtest_runs = _FakeBacktestRunsQuerySet(backtest_runs or [])
        # Default NOT backtest -- these tests exercise SaveCandleExecutor's
        # normal (live/draft) write path. `SaveCandleExecutorTests` cases
        # that specifically want the backtest skip pass `run_mode=BACKTEST`
        # explicitly instead.
        self.run_mode = run_mode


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


def _state(run=None, tick=None, node_outputs=None, executed_nodes=None):
    return ExecutionState(
        tick=tick or _FakeTick(), df=None, run=run or _FakeRun(),
        node_outputs=node_outputs or {}, executed_nodes=executed_nodes or {},
    )


def _state_no_tick(run=None, node_outputs=None, executed_nodes=None):
    """Same shape `WorkflowNodeExecuteView` builds for a "single"/"cascade"
    Execute clicked directly on a non-trigger node with no trigger reached
    in that pass -- `state.tick` genuinely `None`, not just defaulted."""
    return ExecutionState(
        tick=None, df=None, run=run or _FakeRun(),
        node_outputs=node_outputs or {}, executed_nodes=executed_nodes or {},
    )


class _FakeExecutedNode:
    def __init__(self, type_id):
        self.type_id = type_id


class _FakeUpstreamEdge:
    def __init__(self, source_node_id):
        self.source_node_id = source_node_id


def _node_with_upstream(source_node_id=1):
    return FakeNode(incoming_edges=[_FakeUpstreamEdge(source_node_id)])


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
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "BTCUSDT")
        self.assertEqual(result.output["provider"], "binance")
        mock_upsert.assert_called_once()

    def test_execute_backtest_skips_the_write_but_still_reports_success(self):
        """The candle a backtest would "save" already came from this same
        table (`compile_strategy` guarantees full coverage before a backtest
        starts) -- re-upserting it every tick is a redundant remote
        round-trip, confirmed as a real, measurable cost by profiling.
        `engine.py` calls `execute_backtest()` instead of `execute()` when
        `run_mode == BACKTEST` -- this test exercises that method directly,
        the same as any other `NodeExecutor.execute_backtest()` override.
        `execute()` itself (live/paper/draft) is unaffected -- see
        `test_success_with_resolved_provider`."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute_backtest(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "BTCUSDT")
        self.assertEqual(result.output["provider"], "binance")
        mock_upsert.assert_not_called()

    def test_error_when_no_provider_resolvable(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=None))
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "error")
        self.assertIn("data broker account", result.output["message"])
        mock_upsert.assert_not_called()

    def test_error_when_upsert_raises(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.bulk_upsert_candles", side_effect=RuntimeError("db is down")):
            result = SaveCandleExecutor().execute(FakeNode(), _state(run=run))

        self.assertEqual(result.output["status"], "error")
        self.assertEqual(result.output["message"], "db is down")

    def test_no_tick_and_no_upstream_returns_clean_error(self):
        """The real "Execute"/"Execute Cascade" scenario clicked directly on
        this node, unwired, with no trigger reached in the pass -- unlike
        before, this is now genuinely caught with a curated message (previous
        behavior: an uncaught-by-intent `AttributeError` message bubbling up
        through the generic `except Exception`, not a purpose-written one)."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(FakeNode(), _state_no_tick(run=run))

        self.assertEqual(result.output["status"], "error")
        self.assertIn("No candle to save", result.output["message"])
        mock_upsert.assert_not_called()

    def test_upstream_get_candles_saves_full_batch_instead_of_tick(self):
        """Wiring a `get-candles` into this node's input switches it to bulk
        mode: ALL fetched candles get persisted in one upsert call, not just
        the single current tick -- the standalone backfill capability the
        node lacked entirely before (no params, no way to seed a range by
        hand without this)."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        node = _node_with_upstream()
        upstream_output = {
            "status": "success", "symbol": "ETHUSDT", "timeframe": "1h",
            "candles": [
                {"date": "2024-01-01T00:00:00+00:00", "open": 1, "high": 2, "low": 0.5, "close": 1.5,
                 "volume": 100, "close_time": "2024-01-01T01:00:00+00:00"},
                {"date": "2024-01-01T01:00:00+00:00", "open": 1.5, "high": 2.5, "low": 1, "close": 2,
                 "volume": 120, "close_time": "2024-01-01T02:00:00+00:00"},
            ],
        }
        state = _state(
            run=run, node_outputs={1: NodeExecutionResult(output=upstream_output)},
            executed_nodes={1: _FakeExecutedNode("get-candles")},
        )
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "ETHUSDT")
        self.assertEqual(result.output["timeframe"], "1h")
        self.assertEqual(result.output["count"], 2)
        mock_upsert.assert_called_once()
        args, _ = mock_upsert.call_args
        self.assertEqual(args[0], "binance")
        self.assertEqual(args[1], "ETHUSDT")
        self.assertEqual(args[2], "1h")
        self.assertEqual(len(args[3]), 2)

    def test_execute_backtest_skips_the_batch_write_but_still_reports_count(self):
        """Same skip as the single-tick path, for the batch (`get-candles`
        wired in) mode -- `count` still reflects the real batch size even
        though nothing was written, since it already exists in the table."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        node = _node_with_upstream()
        upstream_output = {
            "status": "success", "symbol": "ETHUSDT", "timeframe": "1h",
            "candles": [
                {"date": "2024-01-01T00:00:00+00:00", "open": 1, "high": 2, "low": 0.5, "close": 1.5,
                 "volume": 100, "close_time": "2024-01-01T01:00:00+00:00"},
                {"date": "2024-01-01T01:00:00+00:00", "open": 1.5, "high": 2.5, "low": 1, "close": 2,
                 "volume": 120, "close_time": "2024-01-01T02:00:00+00:00"},
            ],
        }
        state = _state(
            run=run, node_outputs={1: NodeExecutionResult(output=upstream_output)},
            executed_nodes={1: _FakeExecutedNode("get-candles")},
        )
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute_backtest(node, state)

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "ETHUSDT")
        self.assertEqual(result.output["timeframe"], "1h")
        self.assertEqual(result.output["count"], 2)
        mock_upsert.assert_not_called()

    def test_upstream_get_candles_with_no_candles_found_is_a_clean_no_op(self):
        """Upstream ran fine but the requested range had nothing (Scenario A
        from the get-candles review: not an error) -- must report a clean
        `count: 0` success, not silently fall back to saving the current
        tick instead (that would save something DIFFERENT than what was
        actually wired in, masking the empty result)."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        node = _node_with_upstream()
        upstream_output = {"status": "success", "symbol": "ETHUSDT", "timeframe": "1h", "candles": []}
        state = _state(
            run=run, node_outputs={1: NodeExecutionResult(output=upstream_output)},
            executed_nodes={1: _FakeExecutedNode("get-candles")},
        )
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(node, state)

        self.assertEqual(result.output, {
            "status": "success", "symbol": "ETHUSDT", "timeframe": "1h", "count": 0, "provider": "binance",
        })
        mock_upsert.assert_not_called()

    def test_upstream_get_candles_error_propagates_instead_of_falling_back_to_tick(self):
        """If the wired `get-candles` itself failed (e.g. bad symbol config),
        that failure must surface as-is -- falling back to saving the
        current tick instead would silently persist the WRONG candle and
        hide that the intended batch never ran."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        node = _node_with_upstream()
        upstream_output = {"status": "error", "message": "no symbol configured", "candles": []}
        state = _state(
            run=run, node_outputs={1: NodeExecutionResult(output=upstream_output)},
            executed_nodes={1: _FakeExecutedNode("get-candles")},
        )
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertIn("no symbol configured", result.output["message"])
        mock_upsert.assert_not_called()

    def test_upstream_batch_upsert_raising_returns_clean_error(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        node = _node_with_upstream()
        upstream_output = {
            "status": "success", "symbol": "ETHUSDT", "timeframe": "1h",
            "candles": [{"date": "2024-01-01T00:00:00+00:00", "open": 1, "high": 2, "low": 0.5,
                         "close": 1.5, "volume": 100, "close_time": "2024-01-01T01:00:00+00:00"}],
        }
        state = _state(
            run=run, node_outputs={1: NodeExecutionResult(output=upstream_output)},
            executed_nodes={1: _FakeExecutedNode("get-candles")},
        )
        with patch("workflows.execution.nodes.database.bulk_upsert_candles", side_effect=RuntimeError("db is down")):
            result = SaveCandleExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "error", "message": "db is down"})

    def test_non_get_candles_upstream_is_ignored_falls_back_to_tick(self):
        """Wired to anything other than `get-candles` (including `on-candle`
        -- its natural save unit is already the single tick, not its whole
        analysis window): behavior is exactly the pre-existing single-tick
        path, unchanged."""
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        node = _node_with_upstream()
        state = _state(
            run=run, node_outputs={1: NodeExecutionResult(output={"result": True})},
            executed_nodes={1: _FakeExecutedNode("on-candle")},
        )
        with patch("workflows.execution.nodes.database.bulk_upsert_candles") as mock_upsert:
            result = SaveCandleExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "BTCUSDT")
        self.assertIn("time", result.output)
        mock_upsert.assert_called_once()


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

    def test_broker_override_wins_over_resolved_provider(self):
        run = _FakeRun(graph=_FakeGraph(data_broker_account=_FakeBrokerAccount("BINANCE")))
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(FakeNode(config={"broker": "BITUNIX"}), _state(run=run))

        self.assertEqual(mock_history.call_args.kwargs.get("provider"), "bitunix")

    def test_start_date_uses_bounded_range_history(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.nodes.database.get_recent_history") as mock_recent:
            GetCandlesExecutor().execute(FakeNode(config={"start_date": "2023-06-01"}), _state(run=run))

        mock_recent.assert_not_called()
        args, kwargs = mock_history.call_args
        self.assertEqual(args[2], datetime(2023, 6, 1, tzinfo=UTC))
        self.assertEqual(args[3], _FakeTick().open_time)

    def test_end_date_in_the_future_is_clamped_to_the_current_tick(self):
        """Look-ahead bias real, no solo teórico: un `end_date` configurado
        más adelante que la vela actual NUNCA debe filtrarse hacia
        adelante, sin importar qué escriba el usuario."""
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(
                FakeNode(config={"end_date": "2030-01-01"}), _state(run=run, tick=_FakeTick())
            )

        self.assertEqual(mock_history.call_args.kwargs.get("upto"), _FakeTick().open_time)

    def test_end_date_in_the_past_is_respected(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(FakeNode(config={"end_date": "2023-01-01"}), _state(run=run))

        self.assertEqual(mock_history.call_args.kwargs.get("upto"), datetime(2023, 1, 1, tzinfo=UTC))

    def test_start_and_future_end_date_clamps_range_end_to_the_tick(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(
                FakeNode(config={"start_date": "2023-01-01", "end_date": "2030-01-01"}), _state(run=run)
            )

        args, kwargs = mock_history.call_args
        self.assertEqual(args[3], _FakeTick().open_time)

    def test_symbol_override_wins_over_tick_symbol(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(FakeNode(config={"symbol": "ETHUSDT"}), _state(run=run))

        self.assertEqual(mock_history.call_args.args[0], "ETHUSDT")
        self.assertEqual(result.output["symbol"], "ETHUSDT")

    def test_blank_limit_string_falls_back_to_default(self):
        """A number field cleared in the frontend saves as `""`, not an
        absent key -- `.get("limit", 500)` would NOT catch this (the key IS
        present), so `int("")` used to crash uncaught."""
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(FakeNode(config={"limit": ""}), _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(mock_history.call_args.kwargs.get("limit"), 500)

    def test_no_tick_with_explicit_symbol_and_timeframe_succeeds(self):
        """The real "Execute"/"Execute Cascade" scenario clicked directly on
        this node with no trigger reached in the pass -- `state.tick is
        None`. Fully configured (symbol + timeframe), this must succeed
        cleanly instead of crashing with an uncaught AttributeError."""
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(
                FakeNode(config={"symbol": "BTCUSDT", "timeframe": "1h"}), _state_no_tick()
            )

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(result.output["symbol"], "BTCUSDT")
        self.assertEqual(result.output["timeframe"], "1h")
        mock_history.assert_called_once()

    def test_no_tick_and_no_configured_timeframe_falls_back_to_4h(self):
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(FakeNode(config={"symbol": "BTCUSDT"}), _state_no_tick())

        self.assertEqual(mock_history.call_args.args[1], "4h")

    def test_no_tick_and_no_configured_symbol_returns_clean_error(self):
        """No trigger context AND no explicit symbol -- genuinely nothing to
        query. Must return a clean, curated `{"status": "error", ...}`
        output (never an uncaught AttributeError that would halt the rest
        of the pass, see `engine.py`'s `on_error="stop"` default)."""
        result = GetCandlesExecutor().execute(FakeNode(config={}), _state_no_tick())

        self.assertEqual(result.output["status"], "error")
        self.assertIn("symbol", result.output["message"].lower())
        self.assertEqual(result.output["candles"], [])

    def test_symbol_as_expression_resolves_from_another_node(self):
        """`symbol` ahora es `expression_toggle` -- un token
        `{{ $node[...] }}` puede traer el símbolo desde otro nodo (ej. un
        Get Variable), no solo un valor fijo tipeado."""
        run = _FakeRun()
        node = FakeNode(
            config={"symbol": '{{ $node["sym"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="sym")],
        )
        state = _state(run=run, node_outputs={1: NodeExecutionResult(output="ETHUSDT")})
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(node, state)

        self.assertEqual(mock_history.call_args.args[0], "ETHUSDT")
        self.assertEqual(result.output["symbol"], "ETHUSDT")

    def test_limit_as_expression_resolves_from_another_node(self):
        """Cubre también el caso de un valor real (no-string) llegando a
        `_resolve_template` sin token -- el modo Fixed del widget tipado
        (`<Input type="number">`) escribe un número Python real, y
        `resolve_node_template` crashearía si se lo pasara sin el guard de
        tipo (mismo fix aplicado en `strategy_logic.py`)."""
        run = _FakeRun()
        node = FakeNode(
            config={"limit": '{{ $node["lim"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="lim")],
        )
        state = _state(run=run, node_outputs={1: NodeExecutionResult(output=50)})
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            GetCandlesExecutor().execute(node, state)

        self.assertEqual(mock_history.call_args.kwargs.get("limit"), 50)

    def test_limit_fixed_mode_real_number_does_not_crash(self):
        run = _FakeRun()
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(FakeNode(config={"limit": 50}), _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(mock_history.call_args.kwargs.get("limit"), 50)

    def test_start_date_as_expression_resolves_from_another_node(self):
        run = _FakeRun()
        node = FakeNode(
            config={"start_date": '{{ $node["start"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="start")],
        )
        state = _state(run=run, node_outputs={1: NodeExecutionResult(output="2023-06-01")})
        with patch("workflows.execution.nodes.database.get_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.nodes.database.get_recent_history") as mock_recent:
            GetCandlesExecutor().execute(node, state)

        mock_recent.assert_not_called()
        self.assertEqual(mock_history.call_args.args[2], datetime(2023, 6, 1, tzinfo=UTC))

    def test_end_date_unresolved_expression_falls_back_to_no_configured_end(self):
        """Un token sin resolver (nodo desconectado) para `end_date` no debe
        mostrarse crudo ni crashear -- `_resolve_template` degrada a `None`,
        equivalente a no haber configurado `end_date` en absoluto (el clamp
        al tick actual sigue aplicando igual, por otra vía)."""
        run = _FakeRun()
        node = FakeNode(config={"end_date": '{{ $node["missing"].json.value }}'})
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history:
            result = GetCandlesExecutor().execute(node, _state(run=run))

        self.assertEqual(result.output["status"], "success")
        self.assertEqual(mock_history.call_args.kwargs.get("upto"), _FakeTick().open_time)

    def test_no_tick_end_date_still_clamps_to_real_now(self):
        """Without a tick, "now" for the look-ahead clamp becomes real
        wall-clock time instead of the simulated candle's open_time -- still
        "never look into the future", just a different reference point."""
        with patch("workflows.execution.nodes.database.get_recent_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.nodes.database.datetime") as mock_datetime:
            fixed_now = datetime(2025, 6, 1, tzinfo=UTC)
            mock_datetime.now.return_value = fixed_now
            mock_datetime.fromisoformat = datetime.fromisoformat
            GetCandlesExecutor().execute(FakeNode(config={"symbol": "BTCUSDT"}), _state_no_tick())

        self.assertEqual(mock_history.call_args.kwargs.get("upto"), fixed_now)


def _cache_history_df(n=1000, start="2026-01-01", freq="4h"):
    """Historia precargada tal como la deja `PaperBacktestRunner.
    _preload_candle_cache`: la ventana COMPLETA de la corrida, sin recortar."""
    fechas = pd.date_range(start=start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({
        "date": fechas,
        "open": range(n), "high": range(n), "low": range(n),
        "close": [100.0 + i for i in range(n)],
        "volume": [1.0] * n,
        "close_time": fechas,
    })


def _state_with_cache(cache, tick=None, run=None):
    return ExecutionState(
        tick=tick or _FakeTick(), df=None, run=run or _FakeRun(),
        node_outputs={}, executed_nodes={}, candle_cache=cache,
    )


class GetCandlesPreloadedCacheTests(TestCase):
    """`get-candles` resolviendo contra la historia YA cargada en memoria en
    vez de ir a la BD en cada vela (ver `docs/plans/backtest_perf_plan.md`).

    Lo que se está protegiendo acá no es la velocidad -- eso se mide, no se
    testea -- sino que el recorte en memoria devuelva EXACTAMENTE la misma
    ventana que devolvía la consulta, y sobre todo que no se cuele una vela
    del futuro."""

    def setUp(self):
        self.full = _cache_history_df()
        self.cache = {("BTCUSDT", "4h"): self.full}

    def _tick_en(self, i):
        tick = _FakeTick(timeframe="4h")
        tick.open_time = self.full["date"].iloc[i].to_pydatetime()
        return tick

    def test_no_toca_la_base_de_datos_cuando_hay_precarga(self):
        state = _state_with_cache(self.cache, tick=self._tick_en(300))
        with patch("workflows.execution.nodes.database.get_recent_history") as mock_recent, \
             patch("workflows.execution.nodes.database.get_history") as mock_range:
            result = GetCandlesExecutor().execute(FakeNode(config={"timeframe": "4h"}), state)

        self.assertEqual(result.output["status"], "success")
        mock_recent.assert_not_called()
        mock_range.assert_not_called()

    def test_nunca_devuelve_una_vela_posterior_al_tick(self):
        # LA garantía del backtest. Precargar el rango completo sería
        # look-ahead bias puro si el recorte no se aplicara.
        tick = self._tick_en(300)
        state = _state_with_cache(self.cache, tick=tick)
        result = GetCandlesExecutor().execute(FakeNode(config={"timeframe": "4h", "limit": 5000}), state)

        tiempos = [pd.Timestamp(c["date"]) for c in result.output["candles"]]
        self.assertEqual(max(tiempos), pd.Timestamp(tick.open_time))
        self.assertEqual(len(tiempos), 301)  # 0..300 inclusive

    def test_devuelve_la_misma_ventana_que_la_consulta_a_la_bd(self):
        # Equivalencia con `get_recent_history(upto=tick, limit=N)`: las
        # últimas N velas con `time <= tick`, en orden ascendente.
        for i in (0, 1, 250, 499, 999):
            for limit in (1, 50, 500):
                tick = self._tick_en(i)
                state = _state_with_cache(self.cache, tick=tick)
                result = GetCandlesExecutor().execute(
                    FakeNode(config={"timeframe": "4h", "limit": limit}), state)
                esperado = (
                    self.full[self.full["date"] <= tick.open_time]
                    .sort_values("date").tail(limit).reset_index(drop=True)
                )
                obtenido = [pd.Timestamp(c["date"]) for c in result.output["candles"]]
                self.assertEqual(
                    obtenido, list(esperado["date"]),
                    f"ventana distinta en i={i}, limit={limit}",
                )

    def test_start_date_acota_tambien_por_abajo(self):
        inicio = self.full["date"].iloc[100]
        tick = self._tick_en(300)
        state = _state_with_cache(self.cache, tick=tick)
        result = GetCandlesExecutor().execute(
            FakeNode(config={"timeframe": "4h", "limit": 5000,
                             "start_date": inicio.strftime("%Y-%m-%dT%H:%M:%S")}),
            state,
        )
        tiempos = [pd.Timestamp(c["date"]) for c in result.output["candles"]]
        self.assertEqual(min(tiempos), inicio)
        self.assertEqual(max(tiempos), pd.Timestamp(tick.open_time))
        self.assertEqual(len(tiempos), 201)

    def test_un_timeframe_sin_precargar_cae_a_la_base_de_datos(self):
        # La caché es por `(symbol, timeframe)`: un nodo que pida algo que no
        # se precargó debe seguir funcionando, no quedarse sin datos.
        state = _state_with_cache(self.cache, tick=self._tick_en(10))
        with patch("workflows.execution.nodes.database.get_recent_history",
                   return_value=_sample_history_df()) as mock_recent:
            result = GetCandlesExecutor().execute(FakeNode(config={"timeframe": "1d"}), state)

        self.assertEqual(result.output["status"], "success")
        mock_recent.assert_called_once()

    def test_sin_precarga_el_comportamiento_es_el_de_siempre(self):
        # El camino en vivo y el "Execute" del builder nunca traen caché.
        with patch("workflows.execution.nodes.database.get_recent_history",
                   return_value=_sample_history_df()) as mock_recent:
            result = GetCandlesExecutor().execute(FakeNode(), _state())

        self.assertEqual(result.output["status"], "success")
        mock_recent.assert_called_once()

    def test_una_cache_vacia_no_se_confunde_con_ausencia_de_cache(self):
        state = _state_with_cache({("BTCUSDT", "4h"): pd.DataFrame()}, tick=self._tick_en(0))
        with patch("workflows.execution.nodes.database.get_recent_history",
                   return_value=_sample_history_df()) as mock_recent:
            GetCandlesExecutor().execute(FakeNode(config={"timeframe": "4h"}), state)
        mock_recent.assert_called_once()

    def test_los_nodos_aguas_abajo_no_contaminan_la_cache(self):
        # pandas_ta/pandas_luarix escriben columnas sobre el DataFrame que
        # reciben; una vista de la caché compartida se ensuciaría entre velas.
        state = _state_with_cache(self.cache, tick=self._tick_en(300))
        ventana = GetCandlesExecutor._from_cache(
            state, "BTCUSDT", "4h", None, state.tick.open_time, 500)
        ventana["ema_20"] = 1.0
        ventana.loc[0, "close"] = -999.0

        self.assertNotIn("ema_20", self.full.columns)
        self.assertEqual(self.full["close"].iloc[0], 100.0)
