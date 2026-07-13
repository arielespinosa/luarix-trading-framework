from __future__ import annotations

from typing import TYPE_CHECKING

from workflows.execution.graph_utils import has_cycle, reachable_from, trigger_nodes

if TYPE_CHECKING:
    from workflows.models import WorkflowGraph


def validate_for_deploy(graph: "WorkflowGraph") -> list[str]:
    """Validación mínima antes de permitir status=LIVE: al menos un trigger
    conectado a algo más, y sin ciclos. NO es un port completo del validador
    del frontend (graphValidator.ts) — eso queda para más adelante. Los
    "dangling edges" que sí chequea el frontend no aplican aquí: WorkflowEdge
    usa FKs reales a WorkflowNode, Django ya lo garantiza a nivel de BD."""

    errors: list[str] = []

    triggers = trigger_nodes(graph)
    if not triggers:
        errors.append("El grafo no tiene ningún nodo trigger (Manual Trigger / On Candle / etc.).")

    edges = list(graph.edges.all())

    if triggers:
        reachable_from_any_trigger: set[int] = set()
        for trigger in triggers:
            reachable_from_any_trigger |= reachable_from(trigger.pk, edges)
        if reachable_from_any_trigger == {t.pk for t in triggers}:
            errors.append("Ningún trigger está conectado a otro nodo.")

    node_pks = list(graph.nodes.values_list("pk", flat=True))
    if has_cycle(node_pks, edges):
        errors.append("El grafo tiene un ciclo.")

    return errors
