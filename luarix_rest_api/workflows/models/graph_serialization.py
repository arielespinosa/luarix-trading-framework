"""Conversión de un WorkflowGraph a la forma JSON `StrategyGraph` (nodes/edges)
que consume el frontend — funciones puras, sin clases Django. Vive en
`models/` (no en `serializers/` ni `execution/`) porque ambos módulos
necesitan esta lógica (el serializer de lectura, y el snapshot de
lifecycle.py/el sync serializer) y hoy ninguno importa al otro — ponerla en
cualquiera de los dos crearía un ciclo."""


def nodes_to_json(graph) -> list[dict]:
    return [
        {
            "id": node.client_id,
            "type": node.type_id,
            "label": node.label,
            "position": node.position,
            "config": node.config,
            "inputOverrides": node.input_overrides,
        }
        for node in graph.nodes.all()
    ]


def edges_to_json(graph) -> list[dict]:
    return [
        {
            "id": edge.client_id,
            "source": {"nodeId": edge.source_node.client_id, "output": edge.source_port},
            "target": {"nodeId": edge.target_node.client_id, "input": edge.target_port},
        }
        for edge in graph.edges.select_related("source_node", "target_node").all()
    ]
