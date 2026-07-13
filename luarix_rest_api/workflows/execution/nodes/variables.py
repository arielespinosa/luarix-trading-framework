from workflows.execution.base import NodeExecutor
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _upstream_value(node, state: ExecutionState):
    """El valor conectado al puerto "in" — el motor ya ejecutó ese nodo antes
    (orden topológico), su resultado está en state.node_outputs."""
    for edge in state.run.graph.edges.filter(target_node=node):
        upstream = state.node_outputs.get(edge.source_node_id)
        if upstream is not None:
            return upstream.output
    return None


@register_executor
class SetVariableExecutor(NodeExecutor):
    type_key = "set-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        name = node.config.get("name", "myVar")
        value = _upstream_value(node, state)
        state.run.context_data[name] = value
        return NodeExecutionResult(output=value)


@register_executor
class GetVariableExecutor(NodeExecutor):
    type_key = "get-variable"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        name = node.config.get("name", "myVar")
        return NodeExecutionResult(output=state.run.context_data.get(name))
