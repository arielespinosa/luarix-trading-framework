from unittest import TestCase
from unittest.mock import MagicMock

from workflows.models import WorkflowGraphStatus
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
