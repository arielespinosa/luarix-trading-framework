from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import incoming_edges, truthy_output
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _input_values(node, state: ExecutionState) -> dict[str, bool]:
    """Mapea cada puerto de entrada conectado (a/b/c, ver NodeDefinition
    "weighted-score"/"entry-condition") a si su upstream produjo output
    truthy. A diferencia de `_upstream_triggered` (OR ciego sobre todos los
    edges), acá se necesita el detalle por puerto para poder ponderar/combinar.

    `truthy_output` y no `bool(...)`: sin eso, un IF o un Max Filled
    Operations enchufado a un puerto valía SIEMPRE su peso completo (emiten
    un dict de detalle, no un bool), así que no había forma de meter una
    condición compuesta ni un gate de riesgo dentro de un Weighted Score o un
    Entry Condition."""
    values: dict[str, bool] = {}
    for edge in incoming_edges(node, state):
        result = state.node_outputs.get(edge.source_node_id)
        values[edge.target_port] = result is not None and truthy_output(result.output)
    return values


@register_executor
class WeightedScoreExecutor(NodeExecutor):
    """Suma ponderada de los inputs (a/b/c/d/e/f, o cualquier puerto
    agregado con "+", ej. "in7") truthy -- cada puerto tiene su peso en
    `node.config["weight_{port}"]` (0 por defecto, ver el param
    `type="port-weights"` del catálogo, que renderiza un campo por cada
    puerto que el nodo tenga en ese momento). Emite la suma total (float)."""

    type_key = "weighted-score"
    context_key = "score"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        total = 0.0
        for port, truthy in _input_values(node, state).items():
            if not truthy:
                continue
            raw_weight = node.config.get(f"weight_{port}", 0)
            try:
                total += float(raw_weight)
            except (TypeError, ValueError):
                pass
        return NodeExecutionResult(output=total, context_key=self.context_key)


def _safe_float(raw, default: float) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _resolve_template(raw, node, state):
    """Resuelve un token `{{ $node[...] }}` si `raw` es un string que lo
    contiene -- usado por todo param `expression_toggle`. Un valor NO-string
    (ej. un número real escrito por el widget típado en modo Fixed, ver
    `renderBareControl` en el frontend) pasa sin tocar -- `resolve_node_
    template` en sí no tiene guard contra tipos no-string y crashearía.
    Un token que no resuelve (nodo desconectado) degrada a `None` en vez de
    devolver el texto crudo `{{ ... }}`, mismo criterio que `stop-workflow.
    reason`."""
    if not isinstance(raw, str) or "{{" not in raw:
        return raw
    resolved = resolve_node_template(raw, node, state)
    if isinstance(resolved, str) and "{{" in resolved:
        return None
    return resolved


@register_executor
class NumericThresholdExecutor(NodeExecutor):
    """Gate numérico genérico -- el gap que quedó anotado en Fase 5 ("no
    existe todavía un nodo de comparación numérica contra umbral"). Sirve
    para dos casos: (1) el umbral final de un `weighted-score` (output ya es
    un número, `field` vacío -- compara el output directo), y (2) condiciones
    tipo "stochastic sobrevendido" o "cierre cerca de la banda superior de
    BB50" sobre el dict que devuelve un indicador clásico (`field` extrae
    una clave de ese dict; `comparator="near"` + `reference_field` compara
    dos claves del MISMO dict entre sí dentro de una tolerancia -- ej. BB50
    "near band").

    Config: `field` (opcional), `comparator` ("gte"|"lte"|"near"),
    `threshold` (para gte/lte, acepta expresión -- `{{ $node[...] }}`),
    `reference_field`+`tolerance_pct` (para near)."""

    type_key = "numeric-threshold"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        cfg = node.config
        # `not field` (no `field is None`) -- el catálogo guarda "" cuando
        # el usuario deja el campo vacío, nunca `None` literal. Con el
        # chequeo viejo, el caso #1 (comparar el número crudo de un
        # upstream) nunca se alcanzaba en la práctica: ninguna rama de
        # búsqueda matcheaba nunca con field="".
        field = _resolve_template(cfg.get("field"), node, state) or None
        value = None
        for edge in incoming_edges(node, state):
            result = state.node_outputs.get(edge.source_node_id)
            if result is None:
                continue
            candidate = result.output
            if field is not None and isinstance(candidate, dict) and field in candidate:
                value = candidate
                break
            if field is None and isinstance(candidate, (int, float)):
                value = candidate
                break
        if value is None:
            return NodeExecutionResult(output=False)

        comparator = cfg.get("comparator", "gte")
        if comparator == "near":
            reference_field = _resolve_template(cfg.get("reference_field"), node, state) or ""
            if reference_field not in value:
                return NodeExecutionResult(output=False)
            tolerance_pct = _safe_float(_resolve_template(cfg.get("tolerance_pct"), node, state), 0.5)
            base, reference = value[field], value[reference_field]
            output = base != 0 and abs(base - reference) / abs(base) <= tolerance_pct / 100
        else:
            number = value[field] if field is not None else value
            threshold_raw = _resolve_template(cfg.get("threshold", "0"), node, state)
            threshold = 0.0 if isinstance(threshold_raw, bool) else _safe_float(threshold_raw, 0.0)
            output = number >= threshold if comparator == "gte" else number <= threshold
        return NodeExecutionResult(output=bool(output))


@register_executor
class EntryConditionExecutor(NodeExecutor):
    """Combina hasta 3 señales de entrada (a/b/c, o cualquier puerto agregado
    con "+", ej. "in7" -- mismo `_input_values` genérico que `WeightedScoreExecutor`,
    así que un puerto dinámico ya funciona sin código extra) con AND/OR
    (`node.config["logic"]`, ver NodeDefinition "entry-condition") -- permite
    "todas estas condiciones a la vez" o "cualquiera de estas" sin código
    nuevo por estrategia. `side` (long/short) del catálogo YA NO es
    decorativo: si este nodo es el único `entry-condition` que disparó en la
    pasada, `resolve_trade_side` (`_shared.py`) usa ESTE `side` para colocar
    la orden -- solo cae a `Strategy.side` (estático) cuando ninguno o más de
    uno dispararon a la vez. Ver el plan de backtesting genérico.

    Output con detalle (`{result, logic, inputs}`), no un `bool` a secas --
    mismo criterio que `IfExecutor`: sin esto, un `False` no decía CUÁL de
    los inputs bloqueó sin ir a revisar cada upstream por separado. Seguro
    para todo lo que ya lee este nodo (`truthy_output`/`_edge_is_open`, que
    `resolve_trade_side` y el gating de `market-order`/`limit-order` usan)
    -- ambos ya soportan esta forma explícitamente, por el mismo motivo que
    ya la soportan para IF."""

    type_key = "entry-condition"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        inputs = _input_values(node, state)
        logic = node.config.get("logic", "and")
        values = list(inputs.values())
        result = (any(values) if logic == "or" else all(values)) if values else False
        return NodeExecutionResult(output={"result": result, "logic": logic, "inputs": inputs})
