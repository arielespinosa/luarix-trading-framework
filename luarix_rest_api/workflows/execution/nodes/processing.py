"""Processing -- transformaciones genéricas sobre listas/series producidas
por un nodo corriente arriba. Primer executor real de la categoría
"processing" (el resto del catálogo sigue siendo is_executable=False).

Convención de forma de entrada establecida acá: opera sobre
`upstream_value(node, state)` si es list/tuple/pandas.Series; sin
desempaquetado especial por tipo de nodo origen (genérico, no hardcodeado).

Sigue la misma convención success/error de `database.py` (devolver
`{"status": "error", ...}` en vez de lanzar, para que un nodo conectado
pueda ramificar según el resultado -- ver ese archivo para el razonamiento
completo)."""

import pandas as pd

from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _resolve_template(raw, node, state):
    """Resuelve un token `{{ $node[...] }}` si `raw` es un string que lo
    contiene -- `index` es `expression_toggle`, y en modo Fixed el widget
    tipado escribe un número Python real (no un string), que debe pasar sin
    tocar. Un token sin resolver degrada a `None`."""
    if not isinstance(raw, str) or "{{" not in raw:
        return raw
    resolved = resolve_node_template(raw, node, state)
    if isinstance(resolved, str) and "{{" in resolved:
        return None
    return resolved


@register_executor
class ItemAtIndexExecutor(NodeExecutor):
    """Extrae el elemento en la posición `index` de la lista/serie conectada
    a la entrada -- índices negativos soportados nativamente (estilo Python,
    `-1` = último elemento, default)."""

    type_key = "item-at-index"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        upstream = upstream_value(node, state)
        if isinstance(upstream, pd.Series):
            seq = list(upstream)
        elif isinstance(upstream, (list, tuple)):
            seq = list(upstream)
        else:
            return NodeExecutionResult(output={
                "status": "error",
                "message": f"Expected a list/array upstream, got {type(upstream).__name__}",
            })

        raw_index = _resolve_template(node.config.get("index", -1), node, state)
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            return NodeExecutionResult(output={
                "status": "error",
                "message": f"`index` ({raw_index!r}) is not a valid integer.",
            })

        try:
            value = seq[index]
        except IndexError:
            return NodeExecutionResult(output={
                "status": "error",
                "message": f"Index {index} out of range for length {len(seq)}",
                "length": len(seq),
            })
        return NodeExecutionResult(output={
            "status": "success", "value": value, "index": index, "length": len(seq),
        })
