import re

from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import incoming_edges, upstream_value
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
class IfElseExecutor(IfExecutor):
    """Alias funcional de `IfExecutor` bajo el type_key "if-else" -- mismo
    catálogo (params/puertos IDÉNTICOS a "if", confirmado en la revisión
    nodo-a-nodo del grupo Flow Control) y el frontend ya trata "if"/"if-else"
    como el mismo caso en todos lados (`node-properties-dialog.tsx`: editor
    de condiciones, reset de config, mensaje de "sin parámetros"). Sin
    ninguna diferencia real de comportamiento entre los dos -- en vez de
    reimplementar la misma lógica, este type_key reusa el mismo executor."""

    type_key = "if-else"


@register_executor
class StopWorkflowExecutor(NodeExecutor):
    """Detiene el workflow inmediatamente — ningún nodo downstream se ejecuta
    en esta pasada. Lanza WorkflowHalt que el engine captura y rompe el loop,
    logueando el mensaje real de la excepción (ver `engine.py::execute()`)."""

    type_key = "stop-workflow"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        raw_reason = (node.config or {}).get("reason") or ""
        # `expression_toggle` param -- puede traer un token
        # `{{ $node["id"].json.key }}` referenciando el output de otro nodo
        # (ej. el motivo de un Numeric Threshold), no solo texto fijo. Un
        # token que no resuelve (nodo desconectado/removido) degrada al
        # mensaje default en vez de mostrar el texto crudo `{{ ... }}` en el
        # log -- ningún otro campo `expression_toggle` del catálogo expone su
        # token sin resolver al usuario final tampoco (`numeric-threshold`
        # cae a 0.0 vía `_safe_float`, acá no hay coerción numérica que haga
        # ese trabajo gratis, así que se chequea a mano).
        if isinstance(raw_reason, str) and "{{" in raw_reason:
            resolved = resolve_node_template(raw_reason, node, state)
            raw_reason = "" if isinstance(resolved, str) and "{{" in resolved else resolved
        reason = str(raw_reason) if raw_reason else "Workflow halted by Stop Workflow node."
        raise WorkflowHalt(reason)


def _config_bool(value, default: bool = False) -> bool:
    """`node.config` booleanos ya suelen llegar como `bool` real (JSON), pero
    nunca se confía en el tipo a ciegas -- un `"false"` de texto con
    `bool("false")` daría `True` (cualquier string no vacío es truthy en
    Python), el mismo tipo de trampa ya visto en otros params de este
    módulo."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return default


def _resolve_bool(raw, node, state, default: bool = False) -> bool:
    """Igual que `_config_bool`, pero primero resuelve un token
    `{{ $node["id"].json.key }}` si lo hay -- para params `switch` con
    `expression_toggle` (ej. `merge.include_stale`), que en modo Expresión
    guardan el token como string en vez del booleano real."""
    if isinstance(raw, str) and "{{" in raw:
        raw = resolve_node_template(raw, node, state)
    return _config_bool(raw, default)


@register_executor
class MergeExecutor(NodeExecutor):
    """Combina lo que haya llegado en ESTA pasada -- sin esperar ninguna
    rama en particular (ver `FlowJoinExecutor` para eso).

    "Esta pasada" se decide comparando `NodeExecutionResult.produced_at` de
    cada rama contra `state.pass_time` (ambos sellados por `engine.py`, no
    por este executor) -- antes de esto, `state.node_outputs` no distinguía
    un resultado recién calculado de un resto cacheado de una pasada
    ANTERIOR sobre el mismo `WorkflowRun` (`context_data` se acumula entre
    pasadas, nunca se resetea) -- una rama que corrió una sola vez, hace
    muchas velas, seguía apareciendo en el merge para siempre. Verificado
    con un repro real en la revisión nodo-a-nodo del grupo Flow Control.

    Param `Include Stale Branches` (default `False`, corrigiendo el bug de
    arriba): en `True`, restaura el comportamiento de antes a propósito
    (arrastrar la última rama conocida aunque no haya corrido esta pasada)
    para quien lo necesite explícitamente."""

    type_key = "merge"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        config = node.config or {}
        include_stale = _resolve_bool(config.get("include_stale"), node, state, default=False)

        values = []
        # Orden estable A -> B -> C por `target_port`, no el orden de
        # inserción de las aristas en la BD (`WorkflowEdge` no declara
        # `Meta.ordering` -- sin esto, cablear C antes que A podía devolver
        # `[valor_C, valor_A]`).
        for edge in sorted(incoming_edges(node, state), key=lambda e: e.target_port):
            upstream = state.node_outputs.get(edge.source_node_id)
            if upstream is None:
                continue
            is_fresh = upstream.produced_at is not None and upstream.produced_at == state.pass_time
            if is_fresh or include_stale:
                values.append(upstream.output)
        return NodeExecutionResult(output=values)


@register_executor
class FlowJoinExecutor(NodeExecutor):
    """Compuerta AND: abre (`output=True`) solo cuando TODAS las ramas
    conectadas produjeron un resultado truthy EN ESTA MISMA pasada -- cubre
    el caso común de varios pasos/detectores que alimentan el mismo punto de
    continuación, todos alcanzables desde el mismo trigger.

    "Esta misma pasada" es literal, igual que en `MergeExecutor`: se exige
    `upstream.produced_at == state.pass_time`, sin excepción ni param de
    opt-out (a diferencia de `Merge`, este nodo es una primitiva de
    sincronización -- aceptar una rama vieja lo volvería indistinguible de
    "¿alguna vez pasó esto?", que no es lo que promete). Antes de esto, una
    rama que confirmó una sola vez -- hace muchas velas -- seguía contando
    como "truthy" para siempre (mismo bug de fondo que `Merge`, verificado
    con un repro real: el AND-gate se abría en una pasada donde solo UNA
    rama corrió de verdad, con la otra siendo un resto cacheado).

    Límite conocido, sin resolver acá (haría falta estado persistido nuevo
    para sincronizar ramas de triggers distintos entre pasadas separadas,
    fuera de alcance): una rama que cuelga de OTRO trigger y nunca corre en
    la MISMA pasada que esta simplemente nunca cuenta como confirmada --
    con el chequeo de frescura, esto ahora da `False` por la razón correcta
    ("no es de esta pasada"), antes daba `False` por la razón incorrecta
    ("está ausente")."""

    type_key = "flow-join"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        edges = incoming_edges(node, state)
        if not edges:
            return NodeExecutionResult(output=False)
        for edge in edges:
            upstream = state.node_outputs.get(edge.source_node_id)
            is_fresh = (
                upstream is not None
                and upstream.produced_at is not None
                and upstream.produced_at == state.pass_time
            )
            if not is_fresh or not upstream.output:
                return NodeExecutionResult(output=False)
        return NodeExecutionResult(output=True)
