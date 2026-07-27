from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import truthy_output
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
    for edge in node.incoming_edges.all():
        result = state.node_outputs.get(edge.source_node_id)
        values[edge.target_port] = result is not None and truthy_output(result.output)
    return values


@register_executor
class WeightedScoreExecutor(NodeExecutor):
    """Suma ponderada de los inputs (a/b/c/d/e/f) truthy -- cada puerto
    tiene su peso en `node.config["weight_{port}"]` (0 por defecto).
    Emite la suma total (float)."""

    type_key = "weighted-score"
    context_key = "score"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        total = 0.0
        for port, truthy in _input_values(node, state).items():
            if truthy:
                total += float(node.config.get(f"weight_{port}", 0))
        return NodeExecutionResult(output=total, context_key=self.context_key)


@register_executor
class NumericThresholdExecutor(NodeExecutor):
    """Gate numérico genérico -- el gap que quedó anotado en Fase 5 ("no
    existe todavía un nodo de comparación numérica contra umbral"). Sirve
    para dos casos: (1) el umbral final de un `weighted-score` (output ya es
    un número, `field=None` -- compara el output directo), y (2) condiciones
    tipo "stochastic sobrevendido" o "cierre cerca de la banda superior de
    BB50" sobre el dict que devuelve un indicador clásico (`field` extrae
    una clave de ese dict; `comparator="near"` + `reference_field` compara
    dos claves del MISMO dict entre sí dentro de una tolerancia -- ej. BB50
    "near band").

    Config: `field` (opcional), `comparator` ("gte"|"lte"|"near"),
    `threshold` (para gte/lte), `reference_field`+`tolerance_pct` (para near)."""

    type_key = "numeric-threshold"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        cfg = node.config
        field = cfg.get("field")
        value = None
        for edge in node.incoming_edges.all():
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
            reference_field = cfg.get("reference_field", "")
            tolerance_pct = float(cfg.get("tolerance_pct", 0.5))
            base, reference = value[field], value[reference_field]
            output = base != 0 and abs(base - reference) / abs(base) <= tolerance_pct / 100
        else:
            number = value[field] if field is not None else value
            threshold_raw = resolve_node_template(cfg.get("threshold", "0"), node, state)
            threshold = float(threshold_raw) if not isinstance(threshold_raw, bool) else 0.0
            output = number >= threshold if comparator == "gte" else number <= threshold
        return NodeExecutionResult(output=bool(output))


@register_executor
class EntryConditionExecutor(NodeExecutor):
    """Combina hasta 3 señales de entrada (a/b/c) con AND/OR
    (`node.config["logic"]`, ver NodeDefinition "entry-condition") -- permite
    "todas estas condiciones a la vez" o "cualquiera de estas" sin código
    nuevo por estrategia. `side` (long/short) del catálogo YA NO es
    decorativo: si este nodo es el único `entry-condition` que disparó en la
    pasada, `resolve_trade_side` (`_shared.py`) usa ESTE `side` para colocar
    la orden -- solo cae a `Strategy.side` (estático) cuando ninguno o más de
    uno dispararon a la vez. Ver el plan de backtesting genérico."""

    type_key = "entry-condition"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        values = list(_input_values(node, state).values())
        if not values:
            return NodeExecutionResult(output=False)
        logic = node.config.get("logic", "and")
        output = any(values) if logic == "or" else all(values)
        return NodeExecutionResult(output=output)
