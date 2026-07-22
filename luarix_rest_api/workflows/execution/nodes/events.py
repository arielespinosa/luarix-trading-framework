from workflows.execution.base import NodeExecutor
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class OnTickExecutor(NodeExecutor):
    """Trivial: expone el tick actual como salida para el resto del grafo."""

    type_key = "on-tick"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(
            output={
                "symbol": state.tick.symbol,
                "open_time": state.tick.open_time.isoformat(),
                "close": state.tick.close,
            }
        )


@register_executor
class OnCandleExecutor(NodeExecutor):
    """Igual que OnTickExecutor — sin esto el trigger queda SKIPPED y no
    produce output para nodos conectados directo a él (ver docs/plans/bugs.md)."""

    type_key = "on-candle"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(
            output={
                "symbol": state.tick.symbol,
                "open_time": state.tick.open_time.isoformat(),
                "close": state.tick.close,
            }
        )


@register_executor
class ManualTriggerExecutor(NodeExecutor):
    """Trivial: siempre truthy — un disparo manual no trae payload propio."""

    type_key = "manual-trigger"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=True)


@register_executor
class OnStartExecutor(NodeExecutor):
    """Trivial, igual que ManualTriggerExecutor -- el disparo real (una sola
    vez, solo en un deploy fresco, nunca en un resume) lo hace
    `execution/dispatch.py::dispatch_on_start`, llamado desde
    `execution/lifecycle.py`. Este executor no necesita saber nada de eso,
    solo produce un output truthy como cualquier otro trigger sin payload
    propio."""

    type_key = "on-start"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=True)
