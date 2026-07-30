"""ItemAtIndexExecutor -- primer executor real de la categoría "processing".
Índices negativos soportados nativamente (Python); fuera de rango sigue la
convención success/error de database.py (ver ese archivo) en vez de dejar
que el IndexError se propague y corte el pase del engine."""

from unittest import TestCase

import pandas as pd

from workflows.execution.nodes.processing import ItemAtIndexExecutor
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


def _node_and_state(output, index=None):
    config = {} if index is None else {"index": index}
    node = FakeNode(config=config, incoming_edges=[FakeEdge(source_node_id=1, client_id="src")])
    state = make_state(node_outputs={1: NodeExecutionResult(output=output)})
    return node, state


class ItemAtIndexExecutorTests(TestCase):
    def test_default_index_returns_last_element(self):
        node, state = _node_and_state([10, 20, 30])
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output, {"status": "success", "value": 30, "index": -1, "length": 3})

    def test_index_zero_returns_first_element(self):
        node, state = _node_and_state([10, 20, 30], index=0)
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["value"], 10)

    def test_middle_positive_index(self):
        node, state = _node_and_state([10, 20, 30], index=1)
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["value"], 20)

    def test_out_of_range_positive_index_returns_error_not_raise(self):
        node, state = _node_and_state([10, 20, 30], index=10)
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["status"], "error")
        self.assertIn("out of range", result.output["message"])
        self.assertEqual(result.output["length"], 3)

    def test_out_of_range_negative_index_returns_error_not_raise(self):
        node, state = _node_and_state([10, 20, 30], index=-10)
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["status"], "error")

    def test_pandas_series_upstream_supported(self):
        node, state = _node_and_state(pd.Series([1, 2, 3]), index=0)
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["value"], 1)

    def test_non_list_upstream_returns_error(self):
        node, state = _node_and_state({"status": "success"})
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["status"], "error")
        self.assertIn("dict", result.output["message"])

    def test_no_upstream_returns_error(self):
        result = ItemAtIndexExecutor().execute(FakeNode(), make_state())
        self.assertEqual(result.output["status"], "error")
        self.assertIn("NoneType", result.output["message"])

    def test_index_as_expression_resolves_from_another_node(self):
        """`index` ahora es `expression_toggle` -- un token
        `{{ $node[...] }}` puede traer el índice desde otro nodo (ej. un
        contador en `context_data` vía Get Variable)."""
        node = FakeNode(
            config={"index": '{{ $node["idx"].json.value }}'},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="src"),
                FakeEdge(source_node_id=2, client_id="idx"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=[10, 20, 30]),
            2: NodeExecutionResult(output=1),
        })

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "success", "value": 20, "index": 1, "length": 3})

    def test_index_fixed_mode_real_number_does_not_crash(self):
        node, state = _node_and_state([10, 20, 30], index=1)
        result = ItemAtIndexExecutor().execute(node, state)
        self.assertEqual(result.output["value"], 20)

    def test_index_unresolved_expression_returns_curated_error_not_crash(self):
        node = FakeNode(
            config={"index": '{{ $node["missing"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="src")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=[10, 20, 30])})

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertIn("not a valid integer", result.output["message"])
