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

    def test_write_context_as_expression_resolves_from_another_node(self):
        """`write_context` ahora es `expression_toggle` -- un token
        `{{ $node[...] }}` que resuelve a un booleano real (no un string
        "true"/"false") debe interpretarse correctamente."""
        node = FakeNode(
            config={"name": "score", "write_context": '{{ $node["flag"].json.value }}'},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="upstream"),
                FakeEdge(source_node_id=2, client_id="flag"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=73),
            2: NodeExecutionResult(output=False),
        })

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 73)
        self.assertNotIn("variables", state.run.context_data)

    def test_write_context_unresolved_expression_falls_back_to_default_true(self):
        node = FakeNode(
            config={"name": "score", "write_context": '{{ $node["missing"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=73)})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, 73)
        self.assertEqual(state.run.context_data["variables"]["score"], 73)  # default True -- unresolved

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

    def test_object_type_row_parses_its_json_stringified_value_into_a_real_dict(self):
        """The reported bug: `object-value-field.tsx`'s "Add Object" rows
        author their fixed value as a JSON-stringified structure (the same
        underlying string backs both its Form and Dictionary views) --
        without this, that string went straight into context/output
        unparsed, showing as a string in the UI for something that's
        conceptually a dict."""
        rows = [{"name": "fractal", "value": json.dumps({"value": False, "high": 6}), "object_type": "fractal"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"fractal": {"value": False, "high": 6}})
        self.assertEqual(state.run.context_data["variables"]["fractal"], {"value": False, "high": 6})

    def test_object_type_row_with_malformed_json_falls_back_to_the_raw_string(self):
        """An object row's Dictionary view can be mid-edit with invalid
        JSON -- must degrade gracefully (keep the raw text), not crash the
        node, same tolerant style as parse_rows/rows_configured."""
        rows = [{"name": "fractal", "value": "{not valid json", "object_type": "fractal"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"fractal": "{not valid json"})

    def test_plain_row_without_object_type_keeps_a_json_looking_string_as_a_string(self):
        """A plain variable whose authored value just happens to look like
        JSON text (no `object_type` tag) must NOT be parsed -- only rows
        explicitly marked as objects get this treatment."""
        rows = [{"name": "initialized_context", "value": "true"}]
        node = FakeNode(config={"variables": json.dumps(rows)})
        state = make_state()

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"initialized_context": "true"})
        self.assertIsInstance(state.run.context_data["variables"]["initialized_context"], str)

    def test_explicit_empty_variables_does_not_resurrect_stale_legacy_row(self):
        """The actual reported bug: a node saved before the multi-variable
        feature has stale `name`/`value` config left over. Deleting the
        last row sets `variables` to an explicit `"[]"` -- that must be
        respected as "no rows", not treated as "never touched this feature"
        (which would incorrectly fall back to the stale legacy row)."""
        node = FakeNode(
            config={"name": "score", "value": "Hola Mundo 2", "variables": "[]"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="upstream")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=73)})

        result = SetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {})
        self.assertNotIn("score", state.run.context_data.get("variables", {}))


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

    def test_row_with_token_value_resolves_against_that_specific_connected_node(self):
        rows = [{"name": "top", "value": '{{ $node["ob"].json.top }}'}]
        node = FakeNode(
            config={"variables": json.dumps(rows)},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 5.0, "bottom": 4.0})})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"top": 5.0})

    def test_mixed_context_and_input_rows_merge_together(self):
        rows = [{"name": "score"}, {"name": "top", "value": '{{ $node["ob"].json.top }}'}]
        node = FakeNode(
            config={"variables": json.dumps(rows)},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob")],
        )
        state = make_state(
            context_data={"variables": {"score": 42}},
            node_outputs={1: NodeExecutionResult(output={"top": 5.0})},
        )

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"score": 42, "top": 5.0})

    def test_explicit_empty_variables_does_not_resurrect_stale_legacy_read(self):
        """Same bug as SetVariableExecutor's equivalent test -- deleting the
        last row must return an empty merged object, not fall back to
        reading the stale legacy `name` config key."""
        node = FakeNode(config={"name": "score", "variables": "[]"})
        state = make_state(context_data={"variables": {"score": 42}})

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {})

    def test_token_addresses_the_correct_node_among_several_connected(self):
        rows = [{"name": "top", "value": '{{ $node["obB"].json.top }}'}]
        node = FakeNode(
            config={"variables": json.dumps(rows)},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="obA"),
                FakeEdge(source_node_id=2, client_id="obB"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output={"top": 999.0}),
            2: NodeExecutionResult(output={"top": 5.0}),
        })

        result = GetVariableExecutor().execute(node, state)

        self.assertEqual(result.output, {"top": 5.0})
