"""Resolves `{{ $node["<client_id>"].json.<key>}}` tokens (the drag-and-drop
expression tokens authored in the builder UI, see
`lib/expression-preview.ts`/`node-input-data-panel.tsx::fieldToken` in the
frontend) against a running graph's already-computed node outputs.

First real backend consumer of this token syntax -- neither of its two
existing frontend-only consumers (IF conditions, Telegram's `chatId`) have a
registered `NodeExecutor` yet, so nothing has ever resolved these at runtime
before `SetVariableExecutor` (see `execution/nodes/variables.py`).

Addressed by the upstream node's stable `client_id`, never its display
`label` -- node renaming is disabled (see `FlowNodeData.label` in the
frontend's `builder-context.tsx`), so two nodes of the same type sharing a
label feeding the same downstream node is the common case now, not an edge
case. Resolution is scoped to `node`'s own incoming edges only (mirrors the
frontend's `PortConnection[]` scoping in `node-properties-dialog.tsx`) --
never a graph-wide lookup.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from workflows.execution.types import ExecutionState
    from workflows.models import WorkflowNode

_TOKEN_RE_GLOBAL = re.compile(r'\{\{\s*\$node\[\s*"([^"]+)"\s*\]\.json\.([A-Za-z0-9_.]+)\s*\}\}')
_TOKEN_RE_ANCHORED = re.compile(r'^\{\{\s*\$node\[\s*"([^"]+)"\s*\]\.json\.([A-Za-z0-9_.]+)\s*\}\}$')


def _resolve_one(client_id: str, key: str, node: "WorkflowNode", state: "ExecutionState") -> Any:
    """Looks up `client_id` among `node`'s incoming edges' source nodes --
    not graph-wide. A dangling reference (disconnected/removed upstream node,
    or a key that isn't in its output) resolves to `None` rather than
    raising, so one stale token degrades gracefully instead of failing the
    whole node's execution.
    
    Supports dot-separated nested keys (`fractal.low`) — traverses nested
    dicts/lists automatically."""
    # Import local -- evita un ciclo: `_shared.py` importa `resolve_node_
    # template` DE este módulo a nivel de archivo, así que este módulo no
    # puede importar `_shared.py` a nivel de archivo también. `incoming_edges`
    # (el índice en memoria de `state.edges_by_target`, ver el plan de perf)
    # reemplaza la query que este bucle disparaba por cada token `{{ }}`
    # resuelto -- antes potencialmente varias veces por nodo, no una.
    from workflows.execution.nodes._shared import incoming_edges

    for edge in incoming_edges(node, state):
        if edge.source_node.client_id != client_id:
            continue
        result = state.node_outputs.get(edge.source_node_id)
        if result is None:
            return None
        output = result.output
        # Dot-separated nested key: traverse through dicts/lists
        if "." in key:
            parts = key.split(".")
            current = output
            for part in parts:
                if current is None:
                    return None
                if isinstance(current, dict):
                    current = current.get(part)
                elif isinstance(current, (list, tuple)):
                    # For lists, try last item's field (same convention as
                    # single-key list handling below)
                    if current and isinstance(current[-1], dict):
                        current = current[-1].get(part)
                    else:
                        return None
                else:
                    return None
            return current

        if isinstance(output, dict):
            return output.get(key)
        # List outputs (HH/LL/order-blocks etc.): expose the array under
        # "value", and its length under "length"/"count"/"size".
        # Individual field keys (top, bottom, mitigated, etc.) resolve to
        # the LAST item's value -- most recent OB/BOS is what matters.
        if isinstance(output, (list, tuple)):
            if key in ("value", "items"):
                return output
            if key in ("length", "count", "size"):
                return len(output)
            if output and isinstance(output[-1], dict) and key in output[-1]:
                return output[-1].get(key)
            return None
        # Non-dict non-list outputs (scalar/bool) surface as a single
        # synthetic "value" key -- mirrors the frontend's `fieldsFromOutput`
        # convention (`node-properties-dialog.tsx`) so a dragged token from
        # a scalar-shaped output (e.g. Fractal's True/False) resolves here.
        return output if key in ("value", "score") else None
    return None


def resolve_node_template(template: str, node: "WorkflowNode", state: "ExecutionState") -> Any:
    """Whole-string-single-token -> the raw resolved value (preserves type,
    e.g. a real `dict`/`list`/`float`, not a stringified copy) -- matches
    n8n showing a bare value rather than `"[object]"` for a field that's
    nothing but one expression token. Anything else (no tokens, multiple
    tokens, a token plus surrounding text) falls back to stringified
    substitution, leaving any unresolved token's original text untouched.
    Mirrors `resolveExpressionValue`/`resolveExpressionString` in the
    frontend's `lib/expression-preview.ts` exactly."""
    trimmed = template.strip()
    anchored = _TOKEN_RE_ANCHORED.match(trimmed)
    if anchored:
        value = _resolve_one(anchored.group(1), anchored.group(2), node, state)
        return template if value is None else value

    def _sub(m: "re.Match[str]") -> str:
        value = _resolve_one(m.group(1), m.group(2), node, state)
        return m.group(0) if value is None else str(value)

    return _TOKEN_RE_GLOBAL.sub(_sub, template)
