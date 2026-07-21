from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class SetVariableExecutor(NodeExecutor):
    type_key = "set-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        name = node.config.get("name", "myVar")
        raw_value = node.config.get("value", "")
        if raw_value:
            value = resolve_node_template(raw_value, node, state)
        else:
            # Back-compat: every graph authored before the `value` param
            # existed (e.g. strategy 37's `long_set_score`/`short_set_score`,
            # `config: {"name": "score"}` only) behaves exactly as before --
            # the connected Input's value, passed through as-is.
            value = upstream_value(node, state)

        if node.config.get("write_context", True):
            state.run.context_data.setdefault("variables", {})[name] = value
        # Output is always forwarded regardless of the switch -- unchanged
        # existing behavior; only the context write is conditional now.
        return NodeExecutionResult(output=value)


@register_executor
class GetVariableExecutor(NodeExecutor):
    type_key = "get-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if node.config.get("read_context", True):
            name = node.config.get("name", "myVar")
            return NodeExecutionResult(output=state.run.context_data.get("variables", {}).get(name))

        # Pass-through/field-filter mode: extract one field by key from the
        # single upstream node wired into the (now real) "in" port, without
        # touching the strategy context at all.
        field_key = node.config.get("field_key", "")
        upstream = upstream_value(node, state)
        if not field_key:
            return NodeExecutionResult(output=upstream)  # no key chosen yet -- forward as-is
        if isinstance(upstream, dict):
            return NodeExecutionResult(output=upstream.get(field_key))
        return NodeExecutionResult(output=None)
