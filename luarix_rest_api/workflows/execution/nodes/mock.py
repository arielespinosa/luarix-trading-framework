from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class NoteExecutor(NodeExecutor):
    """Pass-through -- Note es una anotación para bocetar un workflow, no
    hace ningún cómputo. El dato de N-1 sigue tal cual hacia N+1."""

    type_key = "note"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=upstream_value(node, state))


@register_executor
class ImageExecutor(NodeExecutor):
    """Pass-through -- mismo criterio que NoteExecutor."""

    type_key = "image"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=upstream_value(node, state))
