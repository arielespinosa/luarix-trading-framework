from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _input_values(node, state: ExecutionState) -> dict[str, bool]:
    """Mapea cada puerto de entrada conectado (a/b/c, ver NodeDefinition
    "weighted-score"/"entry-condition") a si su upstream produjo output
    truthy. A diferencia de `_upstream_triggered` (OR ciego sobre todos los
    edges), acá se necesita el detalle por puerto para poder ponderar/combinar."""
    values: dict[str, bool] = {}
    for edge in node.incoming_edges.all():
        result = state.node_outputs.get(edge.source_node_id)
        values[edge.target_port] = bool(result is not None and result.output)
    return values


@register_executor
class WeightedScoreExecutor(NodeExecutor):
    """Suma ponderada de los inputs (a/b/c) truthy -- score compuesto
    genérico, reusable por cualquier estrategia basada en confluencia de
    señales (ej. scoring de Luis). El catálogo no expone todavía un campo de
    peso por puerto en la UI (NodeDefinition "weighted-score".params == []),
    así que los pesos se configuran directo en `node.config["weights"]`
    (dict puerto->peso, ej. {"a": 2, "b": 1}) hasta que se agregue esa UI."""

    type_key = "weighted-score"
    context_key = "score"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        weights = node.config.get("weights", {})
        total = sum(
            weights.get(port, 1)
            for port, truthy in _input_values(node, state).items()
            if truthy
        )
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
    nuevo por estrategia. `side` (long/short) es informativo del catálogo;
    el lado real de la orden sigue viniendo de Strategy.side (estático)."""

    type_key = "entry-condition"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        values = list(_input_values(node, state).values())
        if not values:
            return NodeExecutionResult(output=False)
        logic = node.config.get("logic", "and")
        output = any(values) if logic == "or" else all(values)
        return NodeExecutionResult(output=output)
