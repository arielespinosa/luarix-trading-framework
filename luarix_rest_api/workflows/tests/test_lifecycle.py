from unittest import TestCase
from unittest.mock import MagicMock, patch

from workflows.execution.compile import CompileResult
from workflows.models import WorkflowDeploymentAction, WorkflowRunMode


def _fake_graph(active_run=None):
    graph = MagicMock()
    graph.active_run = active_run
    graph.active_run_id = active_run.pk if active_run is not None else None
    # `_deploy_compile_lookback` looks for an "on-candle" node to read its
    # timeframe from -- no real trigger node on this fake graph, falls back
    # to the "4h" default (same as `node_execution.py`'s own default).
    graph.nodes.filter.return_value.first.return_value = None
    return graph


class DeployFreshnessTests(TestCase):
    """`_deploy_or_resume` decides whether to fire "On Start" from whether
    the deploy is "fresh". Manual node/cascade testing from the builder
    (`WorkflowNodeExecuteView`) now reuses/creates the graph's real
    `active_run` while in draft -- without the fix under test here, a
    strategy tested in the builder before its first real Deploy would
    silently never fire "On Start", because `active_run_id` would already
    be set by the time deploy() ran."""

    def _patched(self, **overrides):
        patches = {
            "compile_strategy": patch(
                "workflows.execution.lifecycle.compile_strategy", return_value=CompileResult(errors=[])
            ),
            "engine_cls": patch("workflows.execution.lifecycle.WorkflowEngine"),
            "dispatch_on_start": patch("workflows.execution.lifecycle.dispatch_on_start"),
            "snapshot": patch("workflows.execution.lifecycle.WorkflowGraphSnapshot"),
            "record_deployment": patch("workflows.execution.lifecycle._record_deployment"),
            "broadcast": patch("workflows.execution.lifecycle.broadcast_workflow_run_event"),
        }
        patches.update(overrides)
        return patches

    def test_fresh_deploy_with_no_active_run_fires_on_start(self):
        from workflows.execution.lifecycle import _deploy_or_resume

        graph = _fake_graph(active_run=None)
        new_run = MagicMock(run_mode=WorkflowRunMode.ON_CANDLE, pk=1)
        patches = self._patched()
        with patches["compile_strategy"], patches["engine_cls"] as mock_engine_cls, \
             patches["dispatch_on_start"] as mock_dispatch, patches["snapshot"], \
             patches["record_deployment"], patches["broadcast"]:
            mock_engine_cls.return_value.start_run.return_value = new_run
            errors = _deploy_or_resume(graph, WorkflowDeploymentAction.DEPLOY)

        self.assertEqual(errors, [])
        mock_dispatch.assert_called_once()
        self.assertIs(graph.active_run, new_run)

    def test_manual_test_run_before_deploy_still_fires_on_start_and_upgrades_mode(self):
        """The case that would silently fail without the fix: builder
        testing already created a MANUAL-mode active_run in draft; a real
        Deploy must still be treated as fresh -- On Start fires, and the
        SAME run is upgraded to ON_CANDLE in place (not replaced), so the
        context accumulated while testing carries over."""
        from workflows.execution.lifecycle import _deploy_or_resume

        manual_run = MagicMock(run_mode=WorkflowRunMode.MANUAL, pk=7)
        graph = _fake_graph(active_run=manual_run)
        patches = self._patched()
        with patches["compile_strategy"], patches["engine_cls"] as mock_engine_cls, \
             patches["dispatch_on_start"] as mock_dispatch, patches["snapshot"], \
             patches["record_deployment"], patches["broadcast"]:
            errors = _deploy_or_resume(graph, WorkflowDeploymentAction.DEPLOY)

        self.assertEqual(errors, [])
        mock_engine_cls.return_value.start_run.assert_not_called()
        self.assertEqual(manual_run.run_mode, WorkflowRunMode.ON_CANDLE)
        mock_dispatch.assert_called_once()
        self.assertIs(graph.active_run, manual_run)

    def test_resume_of_a_real_run_does_not_refire_on_start(self):
        """Existing behavior that must NOT change: resuming an active_run
        that's already ON_CANDLE (a real pause -> resume) still doesn't
        refire On Start."""
        from workflows.execution.lifecycle import _deploy_or_resume

        real_run = MagicMock(run_mode=WorkflowRunMode.ON_CANDLE, pk=9)
        graph = _fake_graph(active_run=real_run)
        patches = self._patched()
        with patches["compile_strategy"], patches["engine_cls"] as mock_engine_cls, \
             patches["dispatch_on_start"] as mock_dispatch, patches["snapshot"], \
             patches["record_deployment"], patches["broadcast"]:
            errors = _deploy_or_resume(graph, WorkflowDeploymentAction.RESUME)

        self.assertEqual(errors, [])
        mock_dispatch.assert_not_called()
        mock_engine_cls.return_value.start_run.assert_not_called()

    def test_compile_failure_does_not_promote_run_or_go_live(self):
        """New behavior: if `compile_strategy` fails (validation error or
        missing candle coverage), the graph must NOT flip to LIVE and any
        MANUAL-mode `active_run` must NOT be promoted to ON_CANDLE -- the
        deploy attempt leaves everything exactly as it was, so the user can
        fix the problem and retry without losing draft-testing context."""
        from workflows.execution.lifecycle import _deploy_or_resume

        manual_run = MagicMock(run_mode=WorkflowRunMode.MANUAL, pk=3)
        graph = _fake_graph(active_run=manual_run)
        patches = self._patched(
            compile_strategy=patch(
                "workflows.execution.lifecycle.compile_strategy",
                return_value=CompileResult(errors=["'RSI' necesita un valor para 'Period'."]),
            )
        )
        with patches["compile_strategy"], patches["engine_cls"] as mock_engine_cls, \
             patches["dispatch_on_start"] as mock_dispatch, patches["snapshot"], \
             patches["record_deployment"] as mock_record, patches["broadcast"] as mock_broadcast:
            errors = _deploy_or_resume(graph, WorkflowDeploymentAction.DEPLOY)

        self.assertEqual(errors, ["'RSI' necesita un valor para 'Period'."])
        mock_engine_cls.return_value.start_run.assert_not_called()
        mock_dispatch.assert_not_called()
        mock_broadcast.assert_not_called()
        self.assertEqual(manual_run.run_mode, WorkflowRunMode.MANUAL)
        mock_record.assert_called_once_with(graph, WorkflowDeploymentAction.DEPLOY, None, errors)
