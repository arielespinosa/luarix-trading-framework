from unittest import TestCase

from workflows.execution.expr_template import resolve_node_template
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


class ResolveNodeTemplateTests(TestCase):
    def test_single_token_returns_raw_dict_value(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="src")])
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 123.45})})

        result = resolve_node_template('{{ $node["src"].json.top }}', node, state)

        self.assertEqual(result, 123.45)  # raw float, not the string "123.45"

    def test_single_token_returns_raw_list_via_value_key(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="src")])
        state = make_state(node_outputs={1: NodeExecutionResult(output=[1, 2, 3])})

        result = resolve_node_template('{{ $node["src"].json.value }}', node, state)

        self.assertEqual(result, [1, 2, 3])

    def test_non_dict_output_ignores_non_value_key(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="src")])
        state = make_state(node_outputs={1: NodeExecutionResult(output=42)})

        template = '{{ $node["src"].json.top }}'
        result = resolve_node_template(template, node, state)

        # A non-dict output only exposes the synthetic "value" key -- ".top"
        # doesn't resolve, so the unresolved-token fallback (original text)
        # applies, same as a dangling/disconnected reference.
        self.assertEqual(result, template)

    def test_mixed_text_stringifies_the_token(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="src")])
        state = make_state(node_outputs={1: NodeExecutionResult(output={"top": 123.45})})

        result = resolve_node_template('level={{ $node["src"].json.top }}!', node, state)

        self.assertEqual(result, "level=123.45!")

    def test_multiple_tokens_stringify_each(self):
        node = FakeNode(
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a"),
                FakeEdge(source_node_id=2, client_id="b"),
            ]
        )
        state = make_state(
            node_outputs={
                1: NodeExecutionResult(output={"x": 1}),
                2: NodeExecutionResult(output={"y": 2}),
            }
        )

        result = resolve_node_template('{{ $node["a"].json.x }}-{{ $node["b"].json.y }}', node, state)

        self.assertEqual(result, "1-2")

    def test_unresolved_token_left_untouched_in_mixed_text(self):
        node = FakeNode(incoming_edges=[])  # nothing wired upstream
        state = make_state(node_outputs={})

        result = resolve_node_template('value={{ $node["gone"].json.x }}', node, state)

        self.assertEqual(result, 'value={{ $node["gone"].json.x }}')

    def test_unresolved_single_token_returns_original_text(self):
        node = FakeNode(incoming_edges=[])
        state = make_state(node_outputs={})

        template = '{{ $node["gone"].json.x }}'
        result = resolve_node_template(template, node, state)

        self.assertEqual(result, template)

    def test_wrong_client_id_does_not_match_a_different_upstream(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="real")])
        state = make_state(node_outputs={1: NodeExecutionResult(output={"x": 1})})

        template = '{{ $node["not-real"].json.x }}'
        result = resolve_node_template(template, node, state)

        # Unresolved single-token template falls back to the original text
        # (never None) -- same as a disconnected/removed-node reference.
        self.assertEqual(result, template)

    def test_plain_text_with_no_tokens_passes_through(self):
        node = FakeNode(incoming_edges=[])
        state = make_state()

        self.assertEqual(resolve_node_template("just plain text", node, state), "just plain text")
