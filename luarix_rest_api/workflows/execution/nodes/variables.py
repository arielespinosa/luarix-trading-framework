from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import upstream_value
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class SetVariableExecutor(NodeExecutor):
    type_key = "set-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        name = node.config.get("name", "myVar")
        value = upstream_value(node, state)
        state.run.context_data.setdefault("variables", {})[name] = value
        return NodeExecutionResult(output=value)


@register_executor
class GetVariableExecutor(NodeExecutor):
    type_key = "get-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        name = node.config.get("name", "myVar")
        return NodeExecutionResult(output=state.run.context_data.get("variables", {}).get(name))
