import json
from unittest import TestCase

from workflows.execution.nodes.variables import GetVariableExecutor, SetVariableExecutor
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


class SetVariableExecutorTests(TestCase):
    def test_legacy_config_without_value_or_write_context_keys_is_unchanged(self):
        """Strategy 37's `long_set_score`/`short_set_score` nodes have only
        `config: {"name": "score"}` -- must keep writing context AND
        forwarding the upstream value exactly as before this feature."""
        node = FakeNode(
            config={"name": "score"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=73)})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 73)
        self.assertEqual(state.run.context_data["variables"]["score"], 73)

    def test_write_context_false_still_forwards_output_but_skips_context_write(self):
        node = FakeNode(
            config={"name": "score", "write_context": False},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=73)})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 73)
        self.assertNotIn("variables", state.run.context_data)

    def test_blank_value_falls_back_to_upstream_passthrough(self):
        node = FakeNode(
            config={"name": "myOb", "value": ""},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 1.0})})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"top": 1.0})
        self.assertEqual(state.run.context_data["variables"]["myOb"], {"top": 1.0})

    def test_value_template_resolves_against_a_connected_node(self):
        node = FakeNode(
            config={"name": "myOb", "value": '{{ $node["ob"].json.top }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 111.5})})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 111.5)
        self.assertEqual(state.run.context_data["variables"]["myOb"], 111.5)

    def test_multi_row_variables_each_resolve_and_write_context(self):
        rows = [
            {"name": "obTop", "value": '{{ $node["ob"].json.top }}'},
            {"name": "obBottom", "value": '{{ $node["ob"].json.bottom }}'},
        ]
        node = FakeNode(
            config={"variables": json.dumps(rows)},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 10.0, "bottom": 5.0})})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"obTop": 10.0, "obBottom": 5.0})
        self.assertEqual(state.run.context_data["variables"]["obTop"], 10.0)
        self.assertEqual(state.run.context_data["variables"]["obBottom"], 5.0)

    def test_multi_row_variables_write_context_false_skips_context_write(self):
        rows = [{"name": "obTop", "value": '{{ $node["ob"].json.top }}'}]
        node = FakeNode(
            config={"variables": json.dumps(rows), "write_context": False},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 10.0})})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"obTop": 10.0})
        self.assertNotIn("variables", state.run.context_data)

    def test_multi_row_blank_value_falls_back_to_upstream_passthrough(self):
        rows = [{"name": "raw", "value": ""}]
        node = FakeNode(
            config={"variables": json.dumps(rows)},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 1.0})})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"raw": {"top": 1.0}})

    def test_malformed_variables_json_falls_back_to_legacy(self):
        node = FakeNode(
            config={"name": "score", "variables": "not json"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=73)})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 73)
        self.assertEqual(state.run.context_data["variables"]["score"], 73)


class GetVariableExecutorTests(TestCase):
    def test_default_reads_from_context(self):
        node = FakeNode(config={"name": "score"})
        state = make_state(context_data={"variables": {"score": 42}})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 42)

    def test_missing_variable_returns_none(self):
        node = FakeNode(config={"name": "missing"})
        state = make_state(context_data={"variables": {}})

        result = GetVariableExecutor().execute(node, state)

        self.assertIsNone(result.output)

    def test_multi_row_reads_merge_into_one_object(self):
        rows = [{"name": "score"}, {"name": "myOb"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state(context_data={"variables": {"score": 42, "myOb": {"top": 1.0}, "extra": "ignored"}})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": 42, "myOb": {"top": 1.0}})

    def test_multi_row_read_of_missing_name_is_none_in_merged_output(self):
        rows = [{"name": "missing"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state(context_data={"variables": {}})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"missing": None})

    def test_malformed_variables_json_falls_back_to_legacy_read(self):
        node = FakeNode(config={"name": "score", "variables": "not json"})
        state = make_state(context_data={"variables": {"score": 42}})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 42)

    def test_pass_through_field_filter_mode(self):
        node = FakeNode(
            config={"read_context": False, "field_key": "top"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 5.0, "bottom": 4.0})})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 5.0)

    def test_pass_through_without_field_key_forwards_whole_upstream(self):
        node = FakeNode(
            config={"read_context": False, "field_key": ""},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        upstream_output = {"top": 5.0, "bottom": 4.0}
        state = make_state(node_outputs={1: NodeExecutionResult(output=upstream_output)})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, upstream_output)

    def test_pass_through_with_non_dict_upstream_returns_none(self):
        node = FakeNode(
            config={"read_context": False, "field_key": "top"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=42)})

        result = GetVariableExecutor().execute(node, state)

        self.assertIsNone(result.output)
