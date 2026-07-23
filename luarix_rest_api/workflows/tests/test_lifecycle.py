from unittest import TestCase
from unittest.mock import MagicMock, patch

from workflows.models import WorkflowDeploymentAction, WorkflowRunMode


def _fake_graph(active_run=None):
    graph = MagicMock()
    graph.active_run = active_run
    graph.active_run_id = active_run.pk if active_run is not None else None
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
            "validate_for_deploy": patch("workflows.execution.lifecycle.validate_for_deploy", return_value=[]),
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
        new_run = MagicMock(run_mode=WorkflowRunMode.ON_CANDLE)
        patches = self._patched()
        with patches["validate_for_deploy"], patches["engine_cls"] as mock_engine_cls, \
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
        with patches["validate_for_deploy"], patches["engine_cls"] as mock_engine_cls, \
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
        with patches["validate_for_deploy"], patches["engine_cls"] as mock_engine_cls, \
             patches["dispatch_on_start"] as mock_dispatch, patches["snapshot"], \
             patches["record_deployment"], patches["broadcast"]:
            errors = _deploy_or_resume(graph, WorkflowDeploymentAction.RESUME)

        self.assertEqual(errors, [])
        mock_dispatch.assert_not_called()
        mock_engine_cls.return_value.start_run.assert_not_called()
