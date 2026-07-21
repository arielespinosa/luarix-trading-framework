from django.utils import timezone

from workflows.execution.base import NodeExecutor
from workflows.execution.expr import ExpressionError, safe_eval
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.models import WorkflowRunMode


@register_executor
class PrintExecutor(NodeExecutor):
    """Pass-through -- su output ya queda visible en el tab "Logs" existente
    vía el fallback genérico de `summarize_log_entry` (`f"{type}: {output}"`),
    ninguna UI nueva hace falta."""

    type_key = "print"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=upstream_value(node, state))


@register_executor
class DebugLogExecutor(NodeExecutor):
    type_key = "debug-log"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=upstream_value(node, state))


@register_executor
class InspectorExecutor(NodeExecutor):
    type_key = "inspector"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=upstream_value(node, state))


@register_executor
class PerformanceTimerExecutor(NodeExecutor):
    """Mide tiempo transcurrido desde que arrancó el `WorkflowRun`
    (`state.run.started_at`) -- NO un cronómetro por rama: no existe hoy
    ningún reloj más fino (monotonic/perf_counter) por vela/nodo;
    instrumentar eso sería un cambio bastante mayor, fuera de alcance."""

    type_key = "performance-timer"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        elapsed = (timezone.now() - state.run.started_at).total_seconds()
        return NodeExecutionResult(output=elapsed)


@register_executor
class BreakpointExecutor(NodeExecutor):
    """Pausa de verdad SOLO fuera de backtest (`graph.pause()`, mismo botón
    "Pause" ya existente) -- pausar un backtest de miles de velas sin nadie
    mirando para reanudarlo no tiene sentido, así que en backtest esto es
    un pass-through simple que solo deja un log."""

    type_key = "breakpoint"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        value = upstream_value(node, state)
        if state.run.run_mode != WorkflowRunMode.BACKTEST:
            # Import local: `lifecycle.py` importa `engine.py` a nivel de
            # módulo, que a su vez importa este paquete de nodos -- un
            # import a nivel de módulo acá crearía un ciclo.
            from workflows.execution.lifecycle import pause

            pause(state.run.graph, performed_by=None)
        return NodeExecutionResult(output=value)


@register_executor
class AssertExecutor(NodeExecutor):
    """Si `node.config["condition"]` tiene texto, lo evalúa (vía
    `safe_eval`, nunca `eval()` crudo) contra `{value, variables, detectors}`
    -- puede escribir cosas como `variables.myVar > 10` o
    `detectors.equal_levels`. Sin condición, cae a un truthy-check simple
    del valor de entrada. Si falla, levanta `AssertionError` -- entra
    directo al manejo de excepciones YA existente en `engine.py`
    (`status=FAILED`, `error_message`), que ahora SÍ llega al tab "Logs"
    (ver `log_utils.py`)."""

    type_key = "assert"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        value = upstream_value(node, state)
        condition = (node.config.get("condition") or "").strip()

        if condition:
            namespace = {
                "value": value,
                "variables": state.run.context_data.get("variables", {}),
                "detectors": state.run.context_data.get("detectors", {}),
            }
            try:
                passed = bool(safe_eval(condition, namespace))
            except ExpressionError as exc:
                raise AssertionError(f"Assert condition error: {exc}") from exc
        else:
            passed = bool(value)

        if not passed:
            raise AssertionError(f"Assert failed: {condition or value}")
        return NodeExecutionResult(output=value)


@register_executor
class LogExecutor(NodeExecutor):
    """Escribe una línea al log de ejecución de la estrategia. El mensaje
    puede interpolarse con `${upstream}` para referenciar el valor de entrada,
    o ser un texto literal. El nivel (info/warn/error) se configura en
    node.config["level"]."""

    type_key = "log"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        level = node.config.get("level", "info")
        message_template = node.config.get("message", "")
        upstream = upstream_value(node, state)

        if message_template and "${upstream}" in message_template:
            message = message_template.replace("${upstream}", str(upstream))
        elif message_template:
            message = message_template
        else:
            message = str(upstream) if upstream is not None else "(no input)"

        return NodeExecutionResult(output={"level": level, "message": message})
