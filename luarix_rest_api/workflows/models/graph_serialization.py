"""Conversión de un WorkflowGraph a la forma JSON `StrategyGraph` (nodes/edges)
que consume el frontend — funciones puras, sin clases Django. Vive en
`models/` (no en `serializers/` ni `execution/`) porque ambos módulos
necesitan esta lógica (el serializer de lectura, y el snapshot de
lifecycle.py/el sync serializer) y hoy ninguno importa al otro — ponerla en
cualquiera de los dos crearía un ciclo."""

from workflows.models.node_label import format_node_label


def nodes_to_json(graph) -> list[dict]:
    return [
        {
            "id": node.client_id,
            # PK real de Django, expuesto SOLO para que el frontend pueda
            # mostrar "NODE {n}" de forma consistente en nodos con
            # `client_id` no estándar (heredados de grafos armados a mano
            # antes de que el builder generara siempre `node_N` -- ver
            # `luarix/06-patterns/how-to-create-a-node.md` y el frontend,
            # `lib/builder-nodes.ts::formatNodeDisplayId`). Nunca se usa para
            # identificar el nodo en el grafo (eso sigue siendo `client_id`
            # en `id`/aristas/expresiones) -- puramente de despliegue.
            "numericId": node.pk,
            "type": node.type_id,
            # `node.label` es un override manual (rename) -- si nunca se puso
            # uno, se calcula al vuelo desde el template del catálogo + el
            # config ACTUAL del nodo, así una fila vieja/vacía (o un config
            # editado después de crear el nodo) nunca muestra un título
            # congelado o en blanco. select_related("type") en el caller
            # evita N+1 queries acá.
            "label": node.label or format_node_label(node.type.label_template, node.type.label, node.config),
            "position": node.position,
            "config": node.config,
            "inputOverrides": node.input_overrides,
            "disabled": node.disabled,
            "onError": node.on_error,
            "comment": node.comment,
        }
        for node in graph.nodes.select_related("type").all()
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
