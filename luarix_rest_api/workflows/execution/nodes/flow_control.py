import re

from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult, WorkflowHalt

_EXPR_RE = re.compile(r"\$\{(\w+)\}")


def _resolve_value(raw, upstream_data: dict, node=None, state=None):
    """Resuelve tokens de expresión contra el upstream:
    - `{{ $node["id"].json.key }}` (frontend expression tokens) via
      resolve_node_template
    - `${key}` (legacy simple reference) via upstream_data lookup
    - Valor literal como fallback"""
    if not isinstance(raw, str):
        return raw

    # Frontend expression tokens: {{ $node["client_id"].json.field }}
    if "{{" in raw and node is not None and state is not None:
        resolved = resolve_node_template(raw, node, state)
        # resolve_node_template returns the original string if unresolved
        if resolved != raw:
            return resolved

    # Legacy ${key} reference
    match = _EXPR_RE.fullmatch(raw.strip())
    if match:
        key = match.group(1)
        val = upstream_data.get(key)
        if val is not None:
            return val

    # Parsear "true"/"false" como booleano (independiente de mayúsculas)
    if raw.lower() in ("true", "false"):
        return raw.lower() == "true"

    try:
        return float(raw)
    except (ValueError, TypeError):
        return raw


_OPS = {
    "equals": lambda a, b: a == b,
    "not_equals": lambda a, b: a != b,
    "greater_than": lambda a, b: a > b,
    "less_than": lambda a, b: a < b,
    "greater_or_equal": lambda a, b: a >= b,
    "less_or_equal": lambda a, b: a <= b,
    "contains": lambda a, b: str(b) in str(a),
    "not_contains": lambda a, b: str(b) not in str(a),
    "starts_with": lambda a, b: str(a).startswith(str(b)),
    "ends_with": lambda a, b: str(a).endswith(str(b)),
    # `isinstance(a, bool)` se chequea PRIMERO y a propósito: en Python
    # `False == 0` es `True` (bool es subclase de int), así que sin esta
    # exclusión un valor booleano `False` legítimo (ej. el resultado de un
    # gate que sí corrió y dio negativo) se reportaba como "vacío" -- un
    # booleano nunca está "vacío", sea `True` o `False`, el concepto no
    # aplica. Verificado con un repro directo antes de este fix.
    "is_empty": lambda a, _b: not isinstance(a, bool) and (
        a is None or a == "" or a == 0 or (isinstance(a, (list, dict)) and len(a) == 0)
    ),
    "is_not_empty": lambda a, _b: isinstance(a, bool) or (
        a is not None and a != "" and a != 0 and (not isinstance(a, (list, dict)) or len(a) > 0)
    ),
}


@register_executor
class IfExecutor(NodeExecutor):
    """Evalúa condiciones del frontend (cond_* keys) contra el upstream y
    produce un resultado booleano con detalle. El engine poda ramas según el
    resultado (True/false output ports) — nodos conectados al puerto
    incorrecto se saltan (ver engine.py::_should_skip_node)."""

    type_key = "if"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        upstream = upstream_value(node, state)
        upstream_data = upstream if isinstance(upstream, dict) else {}
        config = node.config or {}

        # `or 1`, no default posicional de `.get`: un campo numérico
        # limpiado en el frontend se guarda como `""`, no se borra la key --
        # `.get("cond_count", 1)` NO caía al default porque la key SÍ está
        # presente, y `int("")` crasheaba sin capturar acá, ANTES de evaluar
        # ninguna condición (mismo patrón ya corregido en `get-candles`).
        # Como este es el gate que virtualmente toda estrategia usa para
        # entradas/salidas, un crash acá corta el resto de la pasada entera
        # -- el punto más costoso del catálogo para dejar sin blindar.
        count = int(config.get("cond_count") or 1)
        logic = config.get("logic", "and")
        results = []
        details = []

        for i in range(count):
            left_raw = config.get(f"cond_{i}_left", "")
            op_key = config.get(f"cond_{i}_operator", "equals")
            right_raw = config.get(f"cond_{i}_right", "")

            left = _resolve_value(left_raw, upstream_data, node, state)
            right = _resolve_value(right_raw, upstream_data, node, state)

            op_fn = _OPS.get(op_key)
            if op_fn is None:
                result = False
            else:
                try:
                    result = bool(op_fn(left, right))
                except Exception:
                    result = False

            results.append(result)
            details.append(f"{left} {op_key} {right} -> {result}")

        if logic == "and":
            final = all(results) if results else False
        else:
            final = any(results) if results else False

        return NodeExecutionResult(output={
            "result": final,
            "logic": logic,
            "conditions": details,
            "upstream": upstream_data,
        })


@register_executor
class StopWorkflowExecutor(NodeExecutor):
    """Detiene el workflow inmediatamente — ningún nodo downstream se ejecuta
    en esta pasada. Lanza WorkflowHalt que el engine captura y rompe el loop,
    logueando el mensaje real de la excepción (ver `engine.py::execute()`)."""

    type_key = "stop-workflow"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        reason = (node.config or {}).get("reason") or "Workflow halted by Stop Workflow node."
        raise WorkflowHalt(reason)


@register_executor
class MergeExecutor(NodeExecutor):
    """Combina lo que haya llegado en ESTA pasada -- sin esperar ninguna
    rama en particular (ver `FlowJoinExecutor` para eso). Ramas que no
    corrieron esta pasada (no alcanzables desde el trigger actual) se
    omiten en silencio, no bloquean nada."""

    type_key = "merge"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        values = []
        for edge in node.incoming_edges.all():
            upstream = state.node_outputs.get(edge.source_node_id)
            if upstream is not None:
                values.append(upstream.output)
        return NodeExecutionResult(output=values)


@register_executor
class FlowJoinExecutor(NodeExecutor):
    """Compuerta AND: abre (`output=True`) solo cuando TODAS las ramas
    conectadas produjeron un resultado truthy en ESTA MISMA pasada --
    cubre el caso común de varios pasos/detectores que alimentan el mismo
    punto de continuación, todos alcanzables desde el mismo trigger.

    Límite conocido, no resuelto acá: el motor (`engine.py::execute`) solo
    ejecuta el sub-grafo alcanzable desde UN trigger por pasada
    (`reachable_from`) -- una arista cuyo nodo origen cuelga de un trigger
    DISTINTO simplemente no corre en esta pasada; su ausencia en
    `state.node_outputs` se trata igual que "no truthy todavía", no como
    "esperando una rama real". Sincronizar ramas de triggers distintos
    entre pasadas separadas necesitaría estado persistido nuevo (fuera de
    alcance, ver plan)."""

    type_key = "flow-join"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        edges = list(node.incoming_edges.all())
        if not edges:
            return NodeExecutionResult(output=False)
        for edge in edges:
            upstream = state.node_outputs.get(edge.source_node_id)
            if upstream is None or not upstream.output:
                return NodeExecutionResult(output=False)
        return NodeExecutionResult(output=True)
