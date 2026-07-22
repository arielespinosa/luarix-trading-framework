"""MaxFilledOperationsExecutor -- a diferencia de max-trades (contador
implícito, solo backtest), lee su entrada EXPLÍCITAMENTE cableada
(`upstream_value`) y expone `{"result": bool, ...}` para que
`engine.py::_should_skip_node` (ver test_engine.py) pode la rama true/false
correspondiente."""

from unittest import TestCase

from workflows.execution.nodes.risk import MaxFilledOperationsExecutor
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


class MaxFilledOperationsExecutorTests(TestCase):
    def test_unwired_input_is_free_to_trade_with_note(self):
        result = MaxFilledOperationsExecutor().execute(FakeNode(), make_state())
        self.assertEqual(result.output["result"], True)
        self.assertEqual(result.output["count"], 0)
        self.assertEqual(result.output["note"], "no upstream list wired")

    def test_count_below_default_threshold_is_free(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="positions")])
        state = make_state(node_outputs={1: NodeExecutionResult(output=[])})
        result = MaxFilledOperationsExecutor().execute(node, state)
        self.assertEqual(result.output["result"], True)
        self.assertEqual(result.output["count"], 0)
        self.assertIsNone(result.output["note"])

    def test_count_at_default_threshold_is_blocked(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="positions")])
        state = make_state(node_outputs={1: NodeExecutionResult(output=[{"entry_id": "1"}])})
        result = MaxFilledOperationsExecutor().execute(node, state)
        self.assertEqual(result.output["result"], False)
        self.assertEqual(result.output["count"], 1)
        self.assertEqual(result.output["threshold"], 1)

    def test_higher_configured_threshold_stays_free_with_one_open_position(self):
        node = FakeNode(config={"value": 2}, incoming_edges=[FakeEdge(source_node_id=1, client_id="positions")])
        state = make_state(node_outputs={1: NodeExecutionResult(output=[{"entry_id": "1"}])})
        result = MaxFilledOperationsExecutor().execute(node, state)
        self.assertEqual(result.output["result"], True)
        self.assertEqual(result.output["threshold"], 2)

    def test_non_list_upstream_counts_as_one_with_note(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="weird")])
        state = make_state(node_outputs={1: NodeExecutionResult(output={"status": "success"})})
        result = MaxFilledOperationsExecutor().execute(node, state)
        self.assertEqual(result.output["count"], 1)
        self.assertIn("not a list", result.output["note"])
