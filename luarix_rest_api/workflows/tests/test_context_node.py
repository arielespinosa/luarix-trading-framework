import json
from unittest import TestCase

from workflows.execution.nodes.context import ContextNodeExecutor
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


class ContextNodeExecutorTests(TestCase):
    def test_no_rows_configured_returns_empty_output_and_writes_nothing(self):
        node = FakeNode(config={})
        state = make_state()

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {})
        self.assertNotIn("variables", state.run.context_data)
        self.assertNotIn("detectors", state.run.context_data)

    def test_variable_row_with_literal_value_writes_and_returns_it(self):
        """Sin `vartype`, el valor se guarda tal cual se tipeó (texto) --
        mismo comportamiento ya establecido por `SetVariableExecutor`, no
        hay parseo numérico implícito acá (eso es lo que prueba
        `test_variable_row_respects_vartype_coercion`, con `vartype`
        explícito)."""
        rows = [{"name": "score", "value": "42"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": "42"})
        self.assertEqual(state.run.context_data["variables"]["score"], "42")

    def test_variable_row_blank_value_reads_existing_context_without_overwriting(self):
        """Opción A, confirmada explícitamente: una fila sin valor propio Y
        sin nada real conectado no debe pisar un valor real ya existente --
        solo lo refleja en el output."""
        rows = [{"name": "score", "value": ""}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()
        state.run.context_data["variables"] = {"score": 99}

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": 99})
        self.assertEqual(state.run.context_data["variables"]["score"], 99)  # untouched

    def test_variable_row_blank_value_with_no_existing_context_reads_none(self):
        rows = [{"name": "brand_new", "value": ""}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"brand_new": None})
        self.assertNotIn("variables", state.run.context_data)

    def test_variable_row_blank_value_falls_back_to_connected_input(self):
        rows = [{"name": "score", "value": ""}]
        node = FakeNode(
            config={"variables": json.dumps(rows)},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=15)})
        state.run.context_data["variables"] = {"score": 1}

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": 15})
        self.assertEqual(state.run.context_data["variables"]["score"], 15)

    def test_variable_row_respects_vartype_coercion(self):
        rows = [{"name": "enabled", "value": "true", "vartype": "bool"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()

        result = ContextNodeExecutor().execute(node, state)

        self.assertIs(result.output["enabled"], True)

    def test_structure_row_replaces_the_whole_detector_bucket(self):
        """"Setear" una estructura a mano REEMPLAZA el bucket completo --
        distinto del acumulado automático del motor (bucket.append/extend
        en engine.py), a propósito, confirmado con el usuario."""
        rows = [{"name": "equal_levels", "value": '[{"price": 100}]'}]
        node = FakeNode(config={"structures": json.dumps(rows)})
        state = make_state()
        state.run.context_data["detectors"] = {"equal_levels": [{"price": 1}, {"price": 2}, {"price": 3}]}

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(state.run.context_data["detectors"]["equal_levels"], [{"price": 100}])
        self.assertEqual(result.output, {"equal_levels": [{"price": 100}]})

    def test_structure_row_blank_value_reads_existing_detector_without_overwriting(self):
        rows = [{"name": "equal_levels", "value": ""}]
        node = FakeNode(config={"structures": json.dumps(rows)})
        state = make_state()
        state.run.context_data["detectors"] = {"equal_levels": [{"price": 1}]}

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"equal_levels": [{"price": 1}]})
        self.assertEqual(state.run.context_data["detectors"]["equal_levels"], [{"price": 1}])  # untouched

    def test_structure_row_does_not_apply_vartype_or_object_coercion(self):
        """`structures` no tiene los conceptos `vartype`/`object_type` de
        `variables` -- el valor resuelto se guarda tal cual."""
        rows = [{"name": "raw", "value": "not_a_number", "vartype": "int"}]
        node = FakeNode(config={"structures": json.dumps(rows)})
        state = make_state()

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"raw": "not_a_number"})

    def test_variables_and_structures_both_configured_merge_into_one_output(self):
        var_rows = [{"name": "score", "value": "10", "vartype": "int"}]
        struct_rows = [{"name": "equal_levels", "value": '["a"]'}]
        node = FakeNode(config={"variables": json.dumps(var_rows), "structures": json.dumps(struct_rows)})
        state = make_state()

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": 10, "equal_levels": ["a"]})

    def test_output_never_leaks_internal_engine_bookkeeping(self):
        """El diseño anterior hacía `dict(context_data)` completo -- una fuga
        real de `_internal`/`__cached_outputs__` a cualquier nodo corriente
        abajo. El nuevo diseño nunca hace un passthrough total, así que esto
        ya no puede pasar aunque esas claves existan en context_data."""
        rows = [{"name": "score", "value": "1", "vartype": "int"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()
        state.run.context_data["_internal"] = {"_pending_stop_loss": 95.0}
        state.run.context_data["__cached_outputs__"] = {"someNode": {"secret": True}}

        result = ContextNodeExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": 1})
        self.assertNotIn("_internal", result.output)
        self.assertNotIn("__cached_outputs__", result.output)
