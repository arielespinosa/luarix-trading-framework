import pandas as pd
from unittest import TestCase
from unittest.mock import MagicMock, patch

from workflows.models import WorkflowGraphStatus, WorkflowRunMode
from workflows.viewsets.node_execution import WorkflowNodeExecuteView


class WorkflowNodeExecuteDraftGuardTests(TestCase):
    """Manual node/cascade testing from the builder is only allowed while
    the graph is in draft -- see WorkflowNodeExecuteView's own docstring for
    why (avoids two things writing into the same `active_run` at once)."""

    def _make_view(self, graph_status):
        view = WorkflowNodeExecuteView()
        view.request = MagicMock()
        graph = MagicMock(status=graph_status)
        strategy = MagicMock(workflow_graph=graph)
        view._get_strategy = MagicMock(return_value=strategy)
        return view, graph

    def test_blocks_execution_when_live(self):
        view, graph = self._make_view(WorkflowGraphStatus.LIVE)
        response = view.post(view.request, strategy_id=1, node_client_id="node_1")
        self.assertEqual(response.status_code, 409)

    def test_blocks_execution_when_paused(self):
        view, graph = self._make_view(WorkflowGraphStatus.PAUSED)
        response = view.post(view.request, strategy_id=1, node_client_id="node_1")
        self.assertEqual(response.status_code, 409)

    def test_allows_when_draft_reaches_node_lookup(self):
        """Doesn't assert the full happy path (would need to mock market
        history/engine/etc -- covered by hands-on verification instead, see
        the plan file). Only proves the guard doesn't block in draft: the
        request falls through to the node lookup (404 "not found", not the
        409 the guard would return)."""
        view, graph = self._make_view(WorkflowGraphStatus.DRAFT)
        graph.nodes.select_related.return_value.filter.return_value.first.return_value = None
        response = view.post(view.request, strategy_id=1, node_client_id="missing_node")
        self.assertEqual(response.status_code, 404)


class WorkflowNodeExecuteStopAtTests(TestCase):
    """The actual reported regression: after `stop_at` support was added for
    the context menu's "Execute" (run up to just this node) action, a plain
    "Execute Cascade" call (no `stop_at` in the request body at all) started
    silently truncating at the CLICKED node instead of running the full
    reachable cascade -- confirmed live, a 3-node cascade only ever produced
    1 log row. Root cause: `stop_at` defaulted to `node_client_id` when
    absent, which made `stop_at_pk` always equal the clicked node's own pk
    regardless of whether truncation was actually requested."""

    def _run(self, node_client_id, stop_at=None):
        view = WorkflowNodeExecuteView()
        view.request = MagicMock()
        view.request.data = {"stop_at": stop_at} if stop_at else {}

        target_node = MagicMock(pk=1, client_id=node_client_id)
        trigger_node = MagicMock(pk=1, config={"timeframe": "4h"})

        graph = MagicMock(status=WorkflowGraphStatus.DRAFT, active_run=MagicMock())
        graph.nodes.select_related.return_value.filter.return_value.first.return_value = target_node
        graph.edges.all.return_value = []
        graph.strategy.symbol_id = "BTC-USD"

        strategy = MagicMock(workflow_graph=graph)
        view._get_strategy = MagicMock(return_value=strategy)

        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_node]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1}), \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df), \
             patch("workflows.viewsets.node_execution.NodeExecutionLog") as mock_log, \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            mock_log.objects.filter.return_value.values_list.return_value = []
            mock_log.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            mock_engine = mock_engine_cls.return_value
            mock_engine.execute.return_value = MagicMock(node_outputs={}, executed_nodes={})

            view.post(view.request, strategy_id=1, node_client_id=node_client_id)

        return mock_engine.execute.call_args.kwargs["stop_at_pk"]

    def test_plain_execute_cascade_with_no_stop_at_does_not_truncate(self):
        """No `stop_at` in the request at all -- must run the FULL reachable
        cascade, not stop after the clicked node."""
        self.assertIsNone(self._run("node_4"))

    def test_execute_up_to_a_specific_node_still_truncates_there(self):
        """The actual "Execute" (stop-at-this-node) feature must keep
        working -- only this explicit case should truncate."""
        self.assertEqual(self._run("node_4", stop_at="node_4"), 1)


class WorkflowNodeExecuteOnCandleBrokerTests(TestCase):
    """The actual reported gap: Execute on an "On Candle" trigger used to
    always read `get_recent_history(..., provider=None)` -- whatever was
    cached for ANY broker -- so it behaved identically no matter which real
    Broker sub-node (Binance/Bitunix/...) was actually connected. Now it
    resolves the connected account via `resolve_broker_account_for_on_candle`
    (the same function a real live deployment already uses) and reads THAT
    broker's own data."""

    def _make_common_mocks(self, trigger_node, target_node=None):
        target_node = target_node or trigger_node
        graph = MagicMock(status=WorkflowGraphStatus.DRAFT, active_run=MagicMock())
        graph.nodes.select_related.return_value.filter.return_value.first.return_value = target_node
        graph.edges.all.return_value = []
        graph.strategy.symbol_id = "BTC-USD"

        strategy = MagicMock(workflow_graph=graph)
        view = WorkflowNodeExecuteView()
        view.request = MagicMock()
        view.request.data = {}
        view._get_strategy = MagicMock(return_value=strategy)
        return view, graph

    def test_on_candle_resolves_the_connected_broker_and_reads_its_data(self):
        """The trigger's own type -- not any config flag -- decides whether
        broker resolution kicks in at all."""
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)

        account = MagicMock(broker_id="BINANCE")
        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_node]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1}), \
             patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle", return_value=account) as mock_resolve, \
             patch("workflows.viewsets.node_execution.ensure_coverage") as mock_ensure_coverage, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent, \
             patch("workflows.viewsets.node_execution.NodeExecutionLog") as mock_log, \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            mock_log.objects.filter.return_value.values_list.return_value = []
            mock_log.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            mock_engine = mock_engine_cls.return_value
            mock_engine.execute.return_value = MagicMock(node_outputs={}, executed_nodes={})

            response = view.post(view.request, strategy_id=1, node_client_id="node_4")

        self.assertEqual(response.status_code, 200)
        mock_resolve.assert_called_once_with(trigger_node, graph)
        # ensure_coverage is a no-op for PAPER but must still be CALLED with
        # the resolved account for a real broker -- this is what actually
        # tops up the cache from Binance/Bitunix before reading it back.
        mock_ensure_coverage.assert_called_once()
        self.assertEqual(mock_ensure_coverage.call_args.args[0], account)
        # The whole point: `provider` must be the RESOLVED broker's, not None.
        self.assertEqual(mock_get_recent.call_args.kwargs.get("provider"), "binance")

    def test_on_candle_without_a_resolved_broker_returns_422_and_never_executes(self):
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_node]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1}), \
             patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle", return_value=None), \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            response = view.post(view.request, strategy_id=1, node_client_id="node_4")

        self.assertEqual(response.status_code, 422)
        mock_engine_cls.return_value.execute.assert_not_called()

    def test_paperbroker_subnode_uses_sim_time_and_skips_account_resolution(self):
        """A `paperbroker` sub-node needs no real `BrokerAccount` -- Part 3's
        time-travel path takes over entirely: `resolve_broker_account_for_on_candle`/
        `ensure_coverage` (both meaningless without a real broker) must never
        run, and the reference time fed to `get_recent_history` must be
        whatever `paperbroker_sim_time` returns, not `timezone.now()`."""
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        subnode = MagicMock(type_id="paperbroker", config={"start_date": "2024-01-01"})
        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])
        sim_now = object()

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_node]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1}), \
             patch("workflows.viewsets.node_execution.connected_broker_subnode", return_value=subnode), \
             patch("workflows.viewsets.node_execution.paperbroker_sim_time", return_value=sim_now) as mock_sim_time, \
             patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle") as mock_resolve, \
             patch("workflows.viewsets.node_execution.ensure_coverage") as mock_ensure_coverage, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent, \
             patch("workflows.viewsets.node_execution.paperbroker_execution_broker_for") as mock_broker_for, \
             patch("workflows.viewsets.node_execution.NodeExecutionLog") as mock_log, \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            mock_log.objects.filter.return_value.values_list.return_value = []
            mock_log.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            mock_engine = mock_engine_cls.return_value
            mock_engine.execute.return_value = MagicMock(node_outputs={}, executed_nodes={})

            response = view.post(view.request, strategy_id=1, node_client_id="node_4")

        self.assertEqual(response.status_code, 200)
        mock_resolve.assert_not_called()
        mock_ensure_coverage.assert_not_called()
        mock_sim_time.assert_called_once_with(graph.active_run, "2024-01-01", "1h")
        self.assertIsNone(mock_get_recent.call_args.kwargs.get("provider"))
        self.assertIs(mock_get_recent.call_args.args[2], sim_now)
        # The persistent (not disposable) broker is what gets handed to the
        # engine -- this is the whole point of the time-travel feature (fills
        # surviving between clicks).
        mock_engine.execute.assert_called_once()
        self.assertIs(mock_engine.execute.call_args.kwargs["broker"], mock_broker_for.return_value)

    def test_paperbroker_subnode_without_start_date_returns_422(self):
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        subnode = MagicMock(type_id="paperbroker", config={})

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_node]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1}), \
             patch("workflows.viewsets.node_execution.connected_broker_subnode", return_value=subnode), \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            response = view.post(view.request, strategy_id=1, node_client_id="node_4")

        self.assertEqual(response.status_code, 422)
        mock_engine_cls.return_value.execute.assert_not_called()

    def test_non_on_candle_trigger_skips_broker_resolution_entirely(self):
        """Other trigger types (on-start, manual-trigger, ...) are unrelated
        to broker connectivity -- must keep working exactly as before,
        `provider=None` (whatever's cached for the symbol, any source)."""
        trigger_node = MagicMock(pk=1, type_id="on-start", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_node]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1}), \
             patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle") as mock_resolve, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent, \
             patch("workflows.viewsets.node_execution.NodeExecutionLog") as mock_log, \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            mock_log.objects.filter.return_value.values_list.return_value = []
            mock_log.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            mock_engine = mock_engine_cls.return_value
            mock_engine.execute.return_value = MagicMock(node_outputs={}, executed_nodes={})

            response = view.post(view.request, strategy_id=1, node_client_id="node_4")

        self.assertEqual(response.status_code, 200)
        mock_resolve.assert_not_called()
        self.assertIsNone(mock_get_recent.call_args.kwargs.get("provider"))
