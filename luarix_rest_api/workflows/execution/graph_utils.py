from __future__ import annotations

from collections import defaultdict, deque
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from workflows.models import WorkflowEdge, WorkflowGraph, WorkflowNode


def reachable_from(trigger_pk: int, edges: list["WorkflowEdge"]) -> set[int]:
    """BFS: pks de todos los nodos alcanzables desde `trigger_pk` siguiendo
    los edges hacia adelante (source -> target)."""
    adjacency = defaultdict(list)
    for edge in edges:
        adjacency[edge.source_node_id].append(edge.target_node_id)

    visited = {trigger_pk}
    queue = deque([trigger_pk])
    while queue:
        pk = queue.popleft()
        for neighbor in adjacency[pk]:
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)
    return visited


def has_cycle(node_pks: list[int], edges: list["WorkflowEdge"]) -> bool:
    """Kahn's algorithm: si el orden topológico no logra cubrir todos los
    nodos, queda al menos un ciclo."""
    in_degree = {pk: 0 for pk in node_pks}
    adjacency = defaultdict(list)
    for edge in edges:
        if edge.source_node_id in in_degree and edge.target_node_id in in_degree:
            adjacency[edge.source_node_id].append(edge.target_node_id)
            in_degree[edge.target_node_id] += 1

    queue = deque(pk for pk, degree in in_degree.items() if degree == 0)
    visited_count = 0
    while queue:
        pk = queue.popleft()
        visited_count += 1
        for neighbor in adjacency[pk]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    return visited_count != len(node_pks)


def trigger_nodes(graph: "WorkflowGraph") -> list["WorkflowNode"]:
    """Nodos trigger del grafo — estructuralmente, todo nodo cuyo tipo
    pertenece a la categoría "events" (Manual Trigger, On Candle, On Tick,
    cron, etc. — todos sin puertos de entrada, son puntos de partida)."""
    return list(graph.nodes.filter(type__category_id="events").select_related("type"))
