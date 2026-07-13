from workflows.execution.base import NodeExecutor
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class ContextNodeExecutor(NodeExecutor):
    """Nodo sumidero: el propio motor (engine.py) escribe en
    `state.run.context_data` al procesar los edges entrantes hacia un nodo
    de este tipo (mirando el `context_key` del resultado de cada nodo
    detector conectado) — esta clase solo expone el contexto ya acumulado
    como salida, para que un nodo de decisión conectado a "out" pueda
    leerlo."""

    type_key = "context"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=dict(state.run.context_data))
