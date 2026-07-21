import json

from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _parse_rows(raw) -> list[dict]:
    """Parses the JSON-stringified `VariableRow[]` written by the frontend's
    `variable-list` param (see `lib/builder-nodes.ts::parseVariableRows`) --
    tolerant of missing/malformed input (empty list), mirroring the
    frontend's own defensive parsing."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _resolve_row_value(raw_value, node, state: ExecutionState):
    """A row's own value if authored, else the connected Input's value as-is
    -- same fallback for every row regardless of how many there are (matches
    the "Value" param's own hint text)."""
    if raw_value:
        return resolve_node_template(raw_value, node, state)
    return upstream_value(node, state)


@register_executor
class SetVariableExecutor(NodeExecutor):
    type_key = "set-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        write_context = node.config.get("write_context", True)
        rows = _parse_rows(node.config.get("variables"))

        if rows:
            result = {}
            for row in rows:
                name = row.get("name")
                if not name:
                    continue
                value = _resolve_row_value(row.get("value") or "", node, state)
                result[name] = value
                if write_context:
                    state.run.context_data.setdefault("variables", {})[name] = value
            return NodeExecutionResult(output=result)

        # Back-compat: no `variables` rows configured -- every graph
        # authored before this multi-variable param existed (e.g. strategy
        # 37's `long_set_score`/`short_set_score`, `config: {"name": "score"}`
        # only) behaves EXACTLY as before this feature.
        name = node.config.get("name", "myVar")
        value = _resolve_row_value(node.config.get("value", ""), node, state)
        if write_context:
            state.run.context_data.setdefault("variables", {})[name] = value
        # Output is always forwarded regardless of the switch -- unchanged
        # existing behavior; only the context write is conditional.
        return NodeExecutionResult(output=value)


@register_executor
class GetVariableExecutor(NodeExecutor):
    type_key = "get-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if node.config.get("read_context", True):
            variables = state.run.context_data.get("variables", {})
            rows = _parse_rows(node.config.get("variables"))

            if rows:
                result = {}
                for row in rows:
                    name = row.get("name")
                    if name:
                        result[name] = variables.get(name)
                return NodeExecutionResult(output=result)

            # Back-compat: no `variables` rows configured.
            name = node.config.get("name", "myVar")
            return NodeExecutionResult(output=variables.get(name))

        # Pass-through/field-filter mode -- untouched by multi-variable
        # support, still a single upstream node + single `field_key`.
        field_key = node.config.get("field_key", "")
        upstream = upstream_value(node, state)
        if not field_key:
            return NodeExecutionResult(output=upstream)  # no key chosen yet -- forward as-is
        if isinstance(upstream, dict):
            return NodeExecutionResult(output=upstream.get(field_key))
        return NodeExecutionResult(output=None)
