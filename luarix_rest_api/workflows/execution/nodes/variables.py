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


def _variables_configured(node) -> bool:
    """Whether `node.config["variables"]` is a genuinely parseable list --
    even an explicit `"[]"` (the user deleted the last row) counts as
    "configured" and must be trusted as-is. Absent, `None`, or malformed
    JSON does NOT count -- those fall back to the legacy name/value config
    below, same as before this existed. Deliberately NOT `if rows:` (the
    *parsed* list's truthiness): that was the actual bug -- an explicit
    empty list and "never touched this feature" both parse to `[]`, so
    checking the parsed result can't tell them apart; only checking whether
    parsing itself succeeded can."""
    raw = node.config.get("variables")
    if not raw:
        return False
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return isinstance(parsed, list)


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

        if _variables_configured(node):
            rows = _parse_rows(node.config.get("variables"))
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
        """Cada fila es `{name, value}` -- `value` en blanco significa "lee
        `name` de contexto"; un token `{{ $node["id"].json.key }}` significa
        "lee ese campo de ESE nodo conectado en específico" (mismo mecanismo
        que `SetVariableExecutor._resolve_row_value` ya usa para su propio
        `value`, vía `resolve_node_template` -- resuelve por `client_id`
        real, no "el primer upstream conectado" como `upstream_value()`).
        Sin switch: contexto e input conviven libremente fila por fila, el
        usuario elige de dónde viene cada una desde el picker del frontend."""
        context_vars = state.run.context_data.get("variables", {})

        def resolve(name, raw_value):
            if raw_value:
                return resolve_node_template(raw_value, node, state)
            return context_vars.get(name)

        # Same criterion as SetVariableExecutor above -- an explicit
        # `variables: "[]"` (the user deleted the last row) must never fall
        # back to stale legacy name/value config still sitting on the node.
        if _variables_configured(node):
            rows = _parse_rows(node.config.get("variables"))
            result = {}
            for row in rows:
                name = row.get("name")
                if name:
                    result[name] = resolve(name, row.get("value") or "")
            return NodeExecutionResult(output=result)

        # Back-compat: pre-redesign graphs with no `variables` rows -- this
        # legacy path always meant "read one name from context", from before
        # the (now removed) read_context/field_key switch even existed.
        name = node.config.get("name", "myVar")
        return NodeExecutionResult(output=context_vars.get(name))
