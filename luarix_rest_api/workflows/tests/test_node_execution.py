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
    """Post-refactor (see the plan: "Execute"/"Execute Cascade" no longer
    premeditate market-data resolution -- a node is a closed box, nothing
    resolves a trigger/vela unless the clicked node genuinely IS one).
    `_resolve_trigger_market_data` (the actual broker/ensure_coverage/
    get_recent_history logic, byte-identical content to what used to run
    unconditionally inline) is now a closure handed to `WorkflowEngine.execute`
    as `resolve_trigger_data`, invoked lazily BY THE ENGINE -- since these
    tests mock `WorkflowEngine` entirely, the closure is captured from
    `mock_engine.execute.call_args.kwargs["resolve_trigger_data"]` and called
    directly to exercise it, exactly like the real engine loop would."""

    def _make_common_mocks(self, trigger_node, target_node=None):
        target_node = target_node or trigger_node
        # `target_node.type.category_id == "events"` is the ONLY thing that
        # decides whether this click resolves a trigger at all now -- a bare
        # MagicMock attribute is never equal to the string "events", so this
        # must be set explicitly for these on-candle-trigger scenarios.
        target_node.type.category_id = "events"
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

    def _post_and_get_resolver(self, view):
        """Runs the view (mode="cascade" default, clicked directly on the
        trigger -- same case `execute-cascade.spec.ts`/`paperbroker.spec.ts`/
        `on-candle.spec.ts` already exercise in the browser) and returns the
        `resolve_trigger_data` closure it handed to the (mocked) engine."""
        with patch("workflows.viewsets.node_execution.NodeExecutionLog") as mock_log, \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            mock_log.objects.filter.return_value.values_list.return_value = []
            mock_log.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            mock_engine = mock_engine_cls.return_value
            mock_engine.execute.return_value = MagicMock(node_outputs={}, executed_nodes={})

            response = view.post(view.request, strategy_id=1, node_client_id="node_4")

        resolver = mock_engine.execute.call_args.kwargs["resolve_trigger_data"]
        return response, mock_engine, resolver

    def test_on_candle_resolves_the_connected_broker_and_reads_its_data(self):
        """The trigger's own type -- not any config flag -- decides whether
        broker resolution kicks in at all. `get_candles_from_broker: true`
        is what actually authorizes the (slow, network) `ensure_coverage`
        call -- the user's explicit opt-in from the compile-confirm modal's
        switch."""
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        view.request.data = {"get_candles_from_broker": True}

        account = MagicMock(broker_id="BINANCE")
        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])

        with patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle", return_value=account) as mock_resolve, \
             patch("workflows.viewsets.node_execution.ensure_coverage") as mock_ensure_coverage, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent:
            response, mock_engine, resolver = self._post_and_get_resolver(view)
            self.assertEqual(response.status_code, 200)
            # Nothing resolved yet -- this is the whole point of "just-in-time":
            # the view returning 200 must NOT have already fetched anything.
            mock_resolve.assert_not_called()

            resolver(trigger_node)

        mock_resolve.assert_called_once_with(trigger_node, graph)
        # ensure_coverage is a no-op for PAPER but must still be CALLED with
        # the resolved account for a real broker -- this is what actually
        # tops up the cache from Binance/Bitunix before reading it back.
        mock_ensure_coverage.assert_called_once()
        self.assertEqual(mock_ensure_coverage.call_args.args[0], account)
        # The whole point: `provider` must be the RESOLVED broker's, not None.
        self.assertEqual(mock_get_recent.call_args.kwargs.get("provider"), "binance")

    def test_on_candle_defaults_to_local_cache_and_never_hits_the_broker(self):
        """The actual reported slowness fix: WITHOUT the explicit opt-in
        (`get_candles_from_broker` absent, its real default), an On Candle
        node must still resolve WHICH broker it's connected to (cheap, no
        network -- needed to scope the local read to the right
        provider/partition) but must NEVER call `ensure_coverage` (the slow
        network round-trip) -- it just reads whatever's already cached for
        that broker/symbol/timeframe."""
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        # `_make_common_mocks` already leaves `view.request.data = {}` -- the
        # real default (flag absent = False), asserted explicitly here.

        account = MagicMock(broker_id="BINANCE")
        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])

        with patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle", return_value=account) as mock_resolve, \
             patch("workflows.viewsets.node_execution.ensure_coverage") as mock_ensure_coverage, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent:
            response, mock_engine, resolver = self._post_and_get_resolver(view)
            self.assertEqual(response.status_code, 200)

            resolver(trigger_node)

        # Still resolves the connected account -- needed to know which
        # broker's cached data to read, not to fetch anything new from it.
        mock_resolve.assert_called_once_with(trigger_node, graph)
        mock_ensure_coverage.assert_not_called()
        # Still scoped to the RIGHT broker's cached partition, not "any".
        self.assertEqual(mock_get_recent.call_args.kwargs.get("provider"), "binance")

    def test_on_candle_without_a_resolved_broker_fails_only_that_node_not_the_whole_request(self):
        """Post-refactor: this is no longer a 422 that aborts the request --
        it's a `ValueError` raised INSIDE the lazy resolver, which the
        engine's own generic try/except turns into a FAILED NodeExecutionLog
        for just that node (see engine.py). The view itself has no way to
        know this will happen until the engine actually gets there."""
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)

        with patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle", return_value=None):
            response, mock_engine, resolver = self._post_and_get_resolver(view)
            self.assertEqual(response.status_code, 200)
            mock_engine.execute.assert_called_once()

            with self.assertRaises(ValueError):
                resolver(trigger_node)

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

        with patch("workflows.viewsets.node_execution.connected_broker_subnode", return_value=subnode), \
             patch("workflows.viewsets.node_execution.paperbroker_sim_time", return_value=sim_now) as mock_sim_time, \
             patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle") as mock_resolve, \
             patch("workflows.viewsets.node_execution.ensure_coverage") as mock_ensure_coverage, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent, \
             patch("workflows.viewsets.node_execution.paperbroker_execution_broker_for") as mock_broker_for:
            response, mock_engine, resolver = self._post_and_get_resolver(view)
            self.assertEqual(response.status_code, 200)
            # The persistent (not disposable) broker is what gets handed to
            # the engine -- this is decided upfront by the view (cheap, no
            # network), not deferred like the vela/mercado resolution is.
            self.assertIs(mock_engine.execute.call_args.kwargs["broker"], mock_broker_for.return_value)

            resolver(trigger_node)

        mock_resolve.assert_not_called()
        mock_ensure_coverage.assert_not_called()
        mock_sim_time.assert_called_once_with(graph.active_run, "2024-01-01", "1h")
        self.assertIsNone(mock_get_recent.call_args.kwargs.get("provider"))
        self.assertIs(mock_get_recent.call_args.args[2], sim_now)

    def test_paperbroker_subnode_without_start_date_fails_only_that_node(self):
        trigger_node = MagicMock(pk=1, type_id="on-candle", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        subnode = MagicMock(type_id="paperbroker", config={})

        with patch("workflows.viewsets.node_execution.connected_broker_subnode", return_value=subnode):
            response, mock_engine, resolver = self._post_and_get_resolver(view)
            self.assertEqual(response.status_code, 200)

            with self.assertRaises(ValueError):
                resolver(trigger_node)

    def test_non_on_candle_trigger_skips_broker_resolution_entirely(self):
        """Other trigger types (on-start, manual-trigger, ...) are unrelated
        to broker connectivity -- must keep working exactly as before,
        `provider=None` (whatever's cached for the symbol, any source)."""
        trigger_node = MagicMock(pk=1, type_id="on-start", config={"timeframe": "1h"})
        view, graph = self._make_common_mocks(trigger_node)
        df = pd.DataFrame([{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}])

        with patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle") as mock_resolve, \
             patch("workflows.viewsets.node_execution.get_recent_history", return_value=df) as mock_get_recent:
            response, mock_engine, resolver = self._post_and_get_resolver(view)
            self.assertEqual(response.status_code, 200)

            resolver(trigger_node)

        mock_resolve.assert_not_called()
        self.assertIsNone(mock_get_recent.call_args.kwargs.get("provider"))

    def test_single_or_cascade_on_a_normal_node_never_builds_a_resolver_that_touches_market_data(self):
        """The actual reported bug/fix: clicking "Execute" on a node that
        ISN'T itself a trigger must never resolve broker/timeframe/coverage
        at all -- `trigger_node` stays `None`, so the resolver closure is
        still passed to the engine (uniform signature) but the engine will
        never call it (no `events`-category node in a lone/cascade-from-here
        pass on a plain node)."""
        target_node = MagicMock(pk=26, type_id="if", config={})
        view, graph = self._make_common_mocks(target_node)
        # Override the "events" stamp `_make_common_mocks` sets by default --
        # this test is specifically about a NON-trigger node.
        target_node.type.category_id = "processing"

        with patch("workflows.viewsets.node_execution.resolve_broker_account_for_on_candle") as mock_resolve, \
             patch("workflows.viewsets.node_execution.ensure_coverage") as mock_ensure_coverage, \
             patch("workflows.viewsets.node_execution.get_recent_history") as mock_get_recent:
            response, mock_engine, resolver = self._post_and_get_resolver(view)

        self.assertEqual(response.status_code, 200)
        # `trigger_node` passed to the engine must be None -- nothing in this
        # pass is a trigger, so nothing should ever call the resolver.
        self.assertIsNone(mock_engine.execute.call_args.args[1])
        mock_resolve.assert_not_called()
        mock_ensure_coverage.assert_not_called()
        mock_get_recent.assert_not_called()


class WorkflowNodeExecuteUpToAmbiguousTriggerTests(TestCase):
    """"Execute Up To" es el ÚNICO modo que necesita saber, de antemano,
    cuál es el trigger raíz -- una pregunta ESTRUCTURAL de alcanzabilidad
    ("root -> nodo"), no de datos de mercado. Si el nodo clickeado es
    alcanzable desde más de un trigger real, se le pregunta al frontend en
    vez de elegir uno arbitrariamente -- y los candidatos deben ser
    estrictamente los que alcanzan al nodo, nunca "todos los triggers del
    grafo" (la corrección explícita del usuario sobre la primera versión de
    este plan)."""

    def _make_view(self, target_node, request_data=None):
        graph = MagicMock(status=WorkflowGraphStatus.DRAFT, active_run=MagicMock())
        graph.nodes.select_related.return_value.filter.return_value.first.return_value = target_node
        graph.edges.all.return_value = []
        strategy = MagicMock(workflow_graph=graph)
        view = WorkflowNodeExecuteView()
        view.request = MagicMock()
        view.request.data = request_data if request_data is not None else {"mode": "up_to"}
        view._get_strategy = MagicMock(return_value=strategy)
        return view, graph

    def _run_post(self, view):
        with patch("workflows.viewsets.node_execution.NodeExecutionLog") as mock_log, \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            mock_log.objects.filter.return_value.values_list.return_value = []
            mock_log.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            mock_engine = mock_engine_cls.return_value
            mock_engine.execute.return_value = MagicMock(node_outputs={}, executed_nodes={})
            response = view.post(view.request, strategy_id=1, node_client_id="node_10")
        return response, mock_engine

    def test_only_triggers_that_actually_reach_the_node_are_candidates(self):
        """3 triggers reales en el grafo, pero solo 2 tienen un camino hacia
        adelante que realmente llega al nodo clickeado -- el tercero (rama
        completamente distinta) NUNCA debe aparecer en `ambiguous_triggers`
        ni contar para decidir si hay ambigüedad."""
        target_node = MagicMock(pk=10)
        trigger_a = MagicMock(pk=1, client_id="trigger_a", label="Trigger A")
        trigger_b = MagicMock(pk=2, client_id="trigger_b", label="Trigger B")
        trigger_unrelated = MagicMock(pk=3, client_id="trigger_c", label=None, type=MagicMock(label="Manual Trigger"))
        view, graph = self._make_view(target_node)

        def fake_reachable_from(pk, edges):
            if pk in (1, 2):
                return {pk, 10}
            return {pk}  # trigger_unrelated nunca alcanza al nodo 10

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_a, trigger_b, trigger_unrelated]), \
             patch("workflows.viewsets.node_execution.reachable_from", side_effect=fake_reachable_from), \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            response = view.post(view.request, strategy_id=1, node_client_id="node_10")
            mock_engine_cls.return_value.execute.assert_not_called()

        self.assertEqual(response.status_code, 422)
        candidate_ids = {c["client_id"] for c in response.data["ambiguous_triggers"]}
        self.assertEqual(candidate_ids, {"trigger_a", "trigger_b"})

    def test_trigger_client_id_resolves_the_ambiguity(self):
        target_node = MagicMock(pk=10)
        trigger_a = MagicMock(pk=1, client_id="trigger_a", label="Trigger A")
        trigger_b = MagicMock(pk=2, client_id="trigger_b", label="Trigger B")
        view, graph = self._make_view(target_node, request_data={"mode": "up_to", "trigger_client_id": "trigger_b"})

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_a, trigger_b]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1, 2, 10}):
            response, mock_engine = self._run_post(view)

        self.assertEqual(response.status_code, 200)
        self.assertIs(mock_engine.execute.call_args.args[1], trigger_b)

    def test_single_candidate_no_ambiguity_runs_normally(self):
        """Comportamiento idéntico a hoy cuando no hay ambigüedad real --
        nunca se le pregunta nada al usuario."""
        target_node = MagicMock(pk=10)
        trigger_a = MagicMock(pk=1, client_id="trigger_a", label="Trigger A")
        view, graph = self._make_view(target_node)

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[trigger_a]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value={1, 10}):
            response, mock_engine = self._run_post(view)

        self.assertEqual(response.status_code, 200)
        self.assertIs(mock_engine.execute.call_args.args[1], trigger_a)

    def test_no_trigger_reaches_the_node_returns_422(self):
        target_node = MagicMock(pk=10)
        view, graph = self._make_view(target_node)

        with patch("workflows.viewsets.node_execution.trigger_nodes", return_value=[]), \
             patch("workflows.viewsets.node_execution.reachable_from", return_value=set()), \
             patch("workflows.viewsets.node_execution.WorkflowEngine") as mock_engine_cls:
            response = view.post(view.request, strategy_id=1, node_client_id="node_10")
            mock_engine_cls.return_value.execute.assert_not_called()

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("ambiguous_triggers", response.data)
