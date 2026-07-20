from workflows.execution.base import NodeExecutor
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class MergeExecutor(NodeExecutor):
    """Combina lo que haya llegado en ESTA pasada -- sin esperar ninguna
    rama en particular (ver `FlowJoinExecutor` para eso). Ramas que no
    corrieron esta pasada (no alcanzables desde el trigger actual) se
    omiten en silencio, no bloquean nada."""

    type_key = "merge"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        values = []
        for edge in node.incoming_edges.all():
            upstream = state.node_outputs.get(edge.source_node_id)
            if upstream is not None:
                values.append(upstream.output)
        return NodeExecutionResult(output=values)


@register_executor
class FlowJoinExecutor(NodeExecutor):
    """Compuerta AND: abre (`output=True`) solo cuando TODAS las ramas
    conectadas produjeron un resultado truthy en ESTA MISMA pasada --
    cubre el caso común de varios pasos/detectores que alimentan el mismo
    punto de continuación, todos alcanzables desde el mismo trigger.

    Límite conocido, no resuelto acá: el motor (`engine.py::execute`) solo
    ejecuta el sub-grafo alcanzable desde UN trigger por pasada
    (`reachable_from`) -- una arista cuyo nodo origen cuelga de un trigger
    DISTINTO simplemente no corre en esta pasada; su ausencia en
    `state.node_outputs` se trata igual que "no truthy todavía", no como
    "esperando una rama real". Sincronizar ramas de triggers distintos
    entre pasadas separadas necesitaría estado persistido nuevo (fuera de
    alcance, ver plan)."""

    type_key = "flow-join"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        edges = list(node.incoming_edges.all())
        if not edges:
            return NodeExecutionResult(output=False)
        for edge in edges:
            upstream = state.node_outputs.get(edge.source_node_id)
            if upstream is None or not upstream.output:
                return NodeExecutionResult(output=False)
        return NodeExecutionResult(output=True)
