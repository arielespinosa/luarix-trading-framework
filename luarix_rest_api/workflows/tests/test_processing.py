from unittest import TestCase

import pandas as pd

from workflows.execution.nodes.processing import ItemAtIndexExecutor
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


def _node_with_upstream(config, upstream_output):
    """`item-at-index` con un único upstream (client_id 1) cuyo output ya
    corrió en esta pasada -- mismo patrón que `test_variables.py`."""
    node = FakeNode(config=config, incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")])
    state = make_state(node_outputs={1: NodeExecutionResult(output=upstream_output)})
    return node, state


class ItemAtIndexExecutorTests(TestCase):
    def test_default_index_returns_last_element(self):
        node, state = _node_with_upstream({}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "success", "value": 30, "index": -1, "length": 3})

    def test_positive_index_returns_element(self):
        node, state = _node_with_upstream({"index": 0}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "success", "value": 10, "index": 0, "length": 3})

    def test_negative_index_beyond_first(self):
        node, state = _node_with_upstream({"index": -2}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["value"], 20)

    def test_tuple_upstream_supported(self):
        node, state = _node_with_upstream({"index": 1}, (10, 20, 30))

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "success", "value": 20, "index": 1, "length": 3})

    def test_pandas_series_upstream_supported_and_order_preserved(self):
        series = pd.Series([100.0, 200.0, 300.0])
        node, state = _node_with_upstream({"index": 1}, series)

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "success", "value": 200.0, "index": 1, "length": 3})

    def test_list_of_dict_records_supported(self):
        """Caso de uso real: indexar en una lista de records tipo swing-high
        (dicts con date/open/high/low/close/volume)."""
        records = [
            {"date": "2024-01-01", "high": 101.0},
            {"date": "2024-01-02", "high": 105.0},
        ]
        node, state = _node_with_upstream({"index": -1}, records)

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["value"], {"date": "2024-01-02", "high": 105.0})

    def test_index_out_of_range_positive_returns_structured_error_not_crash(self):
        node, state = _node_with_upstream({"index": 5}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertEqual(result.output["length"], 3)
        self.assertIn("5", result.output["message"])

    def test_index_out_of_range_negative_returns_structured_error(self):
        node, state = _node_with_upstream({"index": -10}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertEqual(result.output["length"], 3)

    def test_empty_list_upstream_returns_structured_error(self):
        node, state = _node_with_upstream({}, [])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {
            "status": "error",
            "message": "Index -1 out of range for length 0",
            "length": 0,
        })

    def test_no_upstream_connection_returns_structured_error(self):
        node = FakeNode(config={})
        state = make_state()

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertIn("NoneType", result.output["message"])

    def test_dict_upstream_returns_structured_error(self):
        """Un upstream tipo `atr`/`bollinger-bands` (dict, no lista) no es
        indexable por posición -- error claro, no un TypeError crudo."""
        node, state = _node_with_upstream({}, {"atr": 1.23})

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertIn("dict", result.output["message"])

    def test_blank_index_config_returns_structured_error_instead_of_crashing(self):
        """Regresión: antes `int(node.config.get("index", -1))` sin
        try/except reventaba con ValueError no capturado ante un campo
        numérico vaciado en el panel -- mismo patrón de bug ya encontrado en
        Database Operations/Flow Control/Market Structure. Debe caer al canal
        de error que el propio nodo ya tiene, no tumbar la pasada entera."""
        node, state = _node_with_upstream({"index": ""}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertIn("index", result.output["message"])

    def test_non_numeric_index_config_returns_structured_error_instead_of_crashing(self):
        node, state = _node_with_upstream({"index": "abc"}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output["status"], "error")
        self.assertIn("abc", result.output["message"])

    def test_float_index_config_truncates_like_python_int(self):
        """Un `size_pct`-style config numérico puede llegar como float (JSON
        `2.0`, no `2`) -- `int()` lo acepta sin romper, comportamiento nativo
        de Python (trunca hacia cero), no un caso a bloquear."""
        node, state = _node_with_upstream({"index": 1.0}, [10, 20, 30])

        result = ItemAtIndexExecutor().execute(node, state)

        self.assertEqual(result.output, {"status": "success", "value": 20, "index": 1, "length": 3})
