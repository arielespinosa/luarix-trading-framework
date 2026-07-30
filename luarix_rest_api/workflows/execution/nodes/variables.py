import json

from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def parse_rows(raw) -> list[dict]:
    """Parses the JSON-stringified `VariableRow[]` written by the frontend's
    `variable-list` param (see `lib/builder-nodes.ts::parseVariableRows`) --
    tolerant of missing/malformed input (empty list), mirroring the
    frontend's own defensive parsing. Público (sin `_`): también lo usa
    `ContextNodeExecutor` para su propio param `structures`, mismo shape de
    fila que `variables` -- ver la revisión nodo-a-nodo del grupo Data."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def rows_configured(node, key: str) -> bool:
    """Whether `node.config[key]` is a genuinely parseable list -- even an
    explicit `"[]"` (the user deleted the last row) counts as "configured"
    and must be trusted as-is. Absent, `None`, or malformed JSON does NOT
    count -- those fall back to the legacy name/value config below, same as
    before this existed. Deliberately NOT `if rows:` (the *parsed* list's
    truthiness): that was the actual bug -- an explicit empty list and
    "never touched this feature" both parse to `[]`, so checking the parsed
    result can't tell them apart; only checking whether parsing itself
    succeeded can. `key` parametrized (was hardcoded `"variables"`) so
    `ContextNodeExecutor` can reuse this for its own `structures` param."""
    raw = node.config.get(key)
    if not raw:
        return False
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return isinstance(parsed, list)


def resolve_row_value(raw_value, node, state: ExecutionState):
    """A row's own value if authored, else the connected Input's value as-is
    -- same fallback for every row regardless of how many there are (matches
    the "Value" param's own hint text). Non-string values (number/bool from
    JSON) are returned directly; strings are resolved as templates. Público:
    también lo usa `ContextNodeExecutor`."""
    if raw_value is not None and raw_value != "":
        if isinstance(raw_value, str):
            return resolve_node_template(raw_value, node, state)
        return raw_value
    return upstream_value(node, state)


def _resolve_bool(raw, node, state, default: bool) -> bool:
    """Para `write_context` (`switch` + `expression_toggle`) -- en modo Fixed
    el widget escribe un booleano real (pasa sin tocar), en modo Expression
    un token `{{ $node[...] }}`. Un token sin resolver degrada al default,
    mismo criterio que `flow_control.py::_resolve_bool`."""
    if isinstance(raw, str) and "{{" in raw:
        resolved = resolve_node_template(raw, node, state)
        if isinstance(resolved, bool):
            return resolved
        if isinstance(resolved, str):
            return resolved.strip().lower() == "true" if "{{" not in resolved else default
        return default
    if isinstance(raw, bool):
        return raw
    return default


def coerce_value(value, vartype: str | None):
    """Cast a resolved row value to the declared vartype (string/int/float/bool).
    No-op (returns value as-is) when vartype is None, empty, or "string".
    If the value is already the correct Python type (number/bool from JSON
    parse), returns it directly."""
    if not vartype or vartype == "string":
        return value
    if vartype == "int":
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return int(value)
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if vartype == "float":
        if isinstance(value, bool):
            return float(value)
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if vartype == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ("true", "1", "yes")
        if isinstance(value, (int, float)):
            return value != 0
        return bool(value)
    return value


def coerce_object_value(value, is_object_row: bool):
    """Object-typed rows ("Add Object" in the builder -- `object_type` set,
    see `lib/builder-nodes.ts::objectTypeCatalog`) author their fixed value
    as a JSON-stringified structure: `object-value-field.tsx` keeps a
    single underlying string for both its Form and Dictionary views (so the
    same row shape works whether the value is being edited as fields or as
    raw JSON text). Without this, that string went straight into
    `context_data`/the node's own output UNPARSED -- context showed a
    "string" for something that's conceptually a dict, and any downstream
    node reading it as a real object would break. Parses it back into the
    real structure here, once, at the one place both context and output are
    populated. Only for rows explicitly marked as objects -- a genuinely
    string-valued plain variable must stay a string. Tolerant of malformed
    JSON (falls back to the raw string) for the same reason
    `parse_rows`/`rows_configured` are -- an object row's Dictionary
    view can be mid-edit with invalid JSON, and that must degrade gracefully
    rather than crash the whole node."""
    if not is_object_row or not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


@register_executor
class SetVariableExecutor(NodeExecutor):
    type_key = "set-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        write_context = _resolve_bool(node.config.get("write_context", True), node, state, default=True)

        if rows_configured(node, "variables"):
            rows = parse_rows(node.config.get("variables"))
            result = {}
            for row in rows:
                name = row.get("name")
                if not name:
                    continue
                value = resolve_row_value(row.get("value") if row.get("value") is not None else "", node, state)
                value = coerce_value(value, row.get("vartype"))
                value = coerce_object_value(value, bool(row.get("object_type")))
                result[name] = value
                if write_context:
                    state.run.context_data.setdefault("variables", {})[name] = value
            return NodeExecutionResult(output=result)

        # Back-compat: no `variables` rows configured -- every graph
        # authored before this multi-variable param existed (e.g. strategy
        # 37's `long_set_score`/`short_set_score`, `config: {"name": "score"}`
        # only) behaves EXACTLY as before this feature.
        name = node.config.get("name", "myVar")
        value = resolve_row_value(node.config.get("value", ""), node, state)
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
        que `SetVariableExecutor` ya usa vía `resolve_row_value` para su
        propio `value`, a través de `resolve_node_template` -- resuelve por
        `client_id` real, no "el primer upstream conectado" como
        `upstream_value()`). Sin switch: contexto e input conviven libremente
        fila por fila, el usuario elige de dónde viene cada una desde el
        picker del frontend."""
        context_vars = state.run.context_data.get("variables", {})

        def resolve(name, raw_value):
            if raw_value:
                return resolve_node_template(raw_value, node, state)
            return context_vars.get(name)

        # Same criterion as SetVariableExecutor above -- an explicit
        # `variables: "[]"` (the user deleted the last row) must never fall
        # back to stale legacy name/value config still sitting on the node.
        if rows_configured(node, "variables"):
            rows = parse_rows(node.config.get("variables"))
            result = {}
            for row in rows:
                name = row.get("name")
                if name:
                    result[name] = resolve(name, row.get("value") if row.get("value") is not None else "")
            return NodeExecutionResult(output=result)

        # Back-compat: pre-redesign graphs with no `variables` rows -- this
        # legacy path always meant "read one name from context", from before
        # the (now removed) read_context/field_key switch even existed.
        name = node.config.get("name", "myVar")
        return NodeExecutionResult(output=context_vars.get(name))
