from __future__ import annotations

from typing import TYPE_CHECKING

from workflows.execution.graph_utils import has_cycle, reachable_from, trigger_nodes

if TYPE_CHECKING:
    from workflows.models import WorkflowGraph


def _port_type_errors(edges: list) -> list[str]:
    """Cada NodeDefinition.inputs/outputs es una lista de puertos
    `{id, label, data_type?}` (ver docs/plans/ -- Type Graph). Un puerto sin
    `data_type` es comodín ("any"), igual que del lado del frontend
    (`lib/builder-port-types.ts::portsCompatible`) -- misma regla acá, para
    que el editor manual (que ya bloquea esto al conectar) y este chequeo de
    último recurso antes de LIVE nunca diverjan en qué cuenta como válido."""
    errors: list[str] = []
    for edge in edges:
        source_ports = edge.source_node.type.outputs
        target_ports = edge.target_node.type.inputs
        source_type = next(
            (p.get("data_type", "any") for p in source_ports if p["id"] == edge.source_port), "any"
        )
        target_type = next(
            (p.get("data_type", "any") for p in target_ports if p["id"] == edge.target_port), "any"
        )
        if "any" in (source_type, target_type):
            continue
        if source_type != target_type:
            errors.append(
                f"'{edge.source_node.type.label}' ({source_type}) no puede conectarse a "
                f"'{edge.target_node.type.label}' ({target_type})."
            )
    return errors


def validate_for_deploy(graph: "WorkflowGraph") -> list[str]:
    """Validación mínima antes de permitir status=LIVE: al menos un trigger
    conectado a algo más, sin ciclos, y sin conexiones de tipo incompatible
    (ver `_port_type_errors`). NO es un port completo del validador del
    frontend (graphValidator.ts) — eso queda para más adelante. Los
    "dangling edges" que sí chequea el frontend no aplican aquí: WorkflowEdge
    usa FKs reales a WorkflowNode, Django ya lo garantiza a nivel de BD."""

    errors: list[str] = []

    triggers = trigger_nodes(graph)
    if not triggers:
        errors.append("El grafo no tiene ningún nodo trigger (Manual Trigger / On Candle / etc.).")

    edges = list(graph.edges.select_related("source_node__type", "target_node__type").all())

    if triggers:
        reachable_from_any_trigger: set[int] = set()
        for trigger in triggers:
            reachable_from_any_trigger |= reachable_from(trigger.pk, edges)
        if reachable_from_any_trigger == {t.pk for t in triggers}:
            errors.append("Ningún trigger está conectado a otro nodo.")

    node_pks = list(graph.nodes.values_list("pk", flat=True))
    if has_cycle(node_pks, edges):
        errors.append("El grafo tiene un ciclo.")

    errors.extend(_port_type_errors(edges))

    return errors
