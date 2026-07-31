from __future__ import annotations

from typing import TYPE_CHECKING

from workflows.execution.graph_utils import has_cycle, reachable_from, trigger_nodes
from workflows.execution.registry import get_executor

if TYPE_CHECKING:
    from workflows.models import WorkflowGraph, WorkflowNode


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


def _missing_subnode_errors(
    graph: "WorkflowGraph", edges: list, nodes: list["WorkflowNode"] | None = None
) -> list[str]:
    """n8n-style sub-nodes: an input port with `is_subnode_slot` + `required`
    (ver `workflows/models/catalog.py::NodeDefinition.node_kind`) must have a
    connected edge before going LIVE — ej. "On Candle" necesita su sub-nodo
    "Broker" conectado. Puramente estructural (mismo Type Graph que
    `_port_type_errors` ya valida arriba se encarga de que solo un sub-nodo
    del `data_type` correcto pueda conectarse ahí en primer lugar).

    Una arista cuyo nodo origen está `disabled=True` NO cuenta como conexión
    real acá -- el motor (engine.py) salta ese nodo sin ejecutarlo, así que
    "conectado pero deshabilitado" debe leer como "no conectado" para la
    validación, o el usuario ve luz verde mientras el motor igual bloquea/
    ignora esa entrada.

    `nodes`, si se pasa (ya con `select_related("type")`), evita una query
    propia -- ver `validate_graph_health`, que trae nodos/edges UNA vez y los
    reusa acá y en las otras dos sub-validaciones."""
    errors: list[str] = []
    connected_slots = {
        (edge.target_node_id, edge.target_port) for edge in edges if not edge.source_node.disabled
    }
    if nodes is None:
        nodes = list(graph.nodes.select_related("type").all())
    for node in nodes:
        for port in node.type.inputs:
            if port.get("is_subnode_slot") and port.get("required"):
                if (node.pk, port["id"]) not in connected_slots:
                    node_label = node.label or node.type.label
                    errors.append(
                        f"'{node_label}' necesita un sub-nodo '{port['label']}' conectado antes de desplegar."
                    )
    return errors


def required_param_problems(graph: "WorkflowGraph", nodes: list["WorkflowNode"] | None = None) -> list[str]:
    """Nodos cuyo tipo declara `required: true` en un param (ver fixture,
    conjunto acotado a los tipos ya ejecutables) pero cuyo `config` no tiene
    un valor real puesto (falta la clave, o está vacío/None/""). `nodes`,
    si se pasa, evita una query propia -- ver `validate_graph_health`.
    Público (no `_`-prefijado) -- también lo usa `compile_strategy`
    (`workflows/execution/compile.py`) como parte de su Fase 1."""
    warnings: list[str] = []
    if nodes is None:
        nodes = list(graph.nodes.select_related("type").all())
    for node in nodes:
        for param in node.type.params:
            if not param.get("required"):
                continue
            value = node.config.get(param["key"])
            if value in (None, ""):
                node_label = node.label or node.type.label
                warnings.append(f"'{node_label}' necesita un valor para '{param['label']}'.")
    return warnings


def unresolvable_get_candles_timeframe_errors(
    graph: "WorkflowGraph", nodes: list["WorkflowNode"] | None = None, edges: list | None = None,
) -> list[str]:
    """Un `get-candles` con `timeframe` en blanco hereda el de la vela que lo
    alcanza en tiempo de ejecución (`tick.timeframe`, ver
    `nodes/database.py::GetCandlesExecutor`) -- pero SOLO un trigger
    `on-candle` carga un `timeframe` real; colgado nada más de un
    `manual-trigger`/`cron`/`on-tick`, ese fallback degrada en silencio a
    `"4h"` (el último `or "4h"` de `GetCandlesExecutor.execute()`), casi
    seguro NO lo que la estrategia quiere -- y `enumerate_candle_needs`
    (`workflows/execution/compile.py`) tampoco puede generarle ninguna
    `CandleNeed`, así que ni siquiera se le garantiza cobertura. Bloquea acá
    (Fase 1, "Validar nodos") en vez de dejar que ese hueco pase
    desapercibido hasta un backtest/deploy que opera sobre el timeframe
    equivocado -- ver el plan de perf de backtesting."""
    if nodes is None:
        nodes = list(graph.nodes.select_related("type").all())
    if edges is None:
        edges = list(graph.edges.select_related("source_node__type", "target_node__type").all())

    blank_timeframe_nodes = [n for n in nodes if n.type_id == "get-candles" and not n.config.get("timeframe")]
    if not blank_timeframe_nodes:
        return []

    on_candle_triggers = [n for n in nodes if n.type_id == "on-candle"]
    reachable_from_on_candle: set[int] = set()
    for trigger in on_candle_triggers:
        reachable_from_on_candle |= reachable_from(trigger.pk, edges)

    errors: list[str] = []
    for node in blank_timeframe_nodes:
        if node.pk not in reachable_from_on_candle:
            node_label = node.label or node.type.label
            errors.append(
                f"'{node_label}' no tiene Timeframe configurado y no está conectado a ningún "
                "trigger 'On Candle' que se lo herede -- indica un Timeframe explícito."
            )
    return errors


def node_executor_validation_errors(graph: "WorkflowGraph") -> list[str]:
    """Corre el nuevo hook opcional `NodeExecutor.validate(node, graph)`
    (`workflows/execution/base.py`, default no-op) para cada nodo
    EJECUTABLE del grafo -- validación semántica propia de cada tipo de
    nodo, más allá de lo genérico ya cubierto arriba (params/sub-nodos
    requeridos, tipos de puerto, ciclos). Solo llamado por
    `workflows/execution/compile.py::compile_strategy` -- ningún executor
    tiene overrides todavía (el hook queda listo para usarse
    incrementalmente), así que esto no cambia ningún comportamiento hasta
    que un executor concreto lo sobrescriba."""
    errors: list[str] = []
    for node in graph.nodes.select_related("type").filter(type__is_executable=True):
        executor = get_executor(node.type_id)
        if executor is None:
            continue
        node_label = node.label or node.type.label
        for message in executor.validate(node, graph):
            errors.append(f"'{node_label}': {message}")
    return errors


def _orphan_node_warnings(
    graph: "WorkflowGraph", edges: list, nodes: list["WorkflowNode"] | None = None
) -> list[str]:
    """Nodo sin NINGUNA arista (ni entrante ni saliente) -- no es candidato a
    trigger legítimo (esos ya se cubren en `validate_for_deploy`), es
    simplemente un nodo suelto en el canvas que nunca corre ni aporta nada."""
    connected_pks: set[int] = set()
    for edge in edges:
        connected_pks.add(edge.source_node_id)
        connected_pks.add(edge.target_node_id)

    warnings: list[str] = []
    if nodes is None:
        nodes = list(graph.nodes.select_related("type").all())
    for node in nodes:
        if node.pk not in connected_pks:
            node_label = node.label or node.type.label
            warnings.append(f"'{node_label}' no está conectado a nada.")
    return warnings


def validate_for_deploy(
    graph: "WorkflowGraph",
    *,
    nodes: list["WorkflowNode"] | None = None,
    edges: list | None = None,
) -> list[str]:
    """Validación mínima antes de permitir status=LIVE: al menos un trigger
    conectado a algo más, sin ciclos, y sin conexiones de tipo incompatible
    (ver `_port_type_errors`). NO es un port completo del validador del
    frontend (graphValidator.ts) — eso queda para más adelante. Los
    "dangling edges" que sí chequea el frontend no aplican aquí: WorkflowEdge
    usa FKs reales a WorkflowNode, Django ya lo garantiza a nivel de BD.

    `nodes`/`edges`, si se pasan ya cargados (`select_related` incluido),
    evitan que esta función dispare sus propias queries -- usado por
    `validate_graph_health` (corre en CADA sync del grafo) para traer nodos/
    edges UNA sola vez y pasarlos acá y a las sub-validaciones de warnings,
    en vez de cada una re-consultando por su cuenta."""

    errors: list[str] = []

    if nodes is not None:
        # Deriva triggers de la lista ya cargada en vez de una query propia
        # (`trigger_nodes(graph)` hace exactamente ese filtro, pero contra
        # la BD) -- mismo criterio ("categoría events"), sin round-trip.
        triggers = [n for n in nodes if n.type.category_id == "events"]
    else:
        triggers = trigger_nodes(graph)
    if not triggers:
        errors.append("El grafo no tiene ningún nodo trigger (Manual Trigger / On Candle / etc.).")

    if edges is None:
        edges = list(graph.edges.select_related("source_node__type", "target_node__type").all())

    if triggers:
        reachable_from_any_trigger: set[int] = set()
        for trigger in triggers:
            reachable_from_any_trigger |= reachable_from(trigger.pk, edges)
        if reachable_from_any_trigger == {t.pk for t in triggers}:
            errors.append("Ningún trigger está conectado a otro nodo.")

    node_pks = [n.pk for n in nodes] if nodes is not None else list(graph.nodes.values_list("pk", flat=True))
    if has_cycle(node_pks, edges):
        errors.append("El grafo tiene un ciclo.")

    errors.extend(_port_type_errors(edges))
    errors.extend(_missing_subnode_errors(graph, edges, nodes))

    return errors


def validate_graph_health(graph: "WorkflowGraph") -> list[dict]:
    """Superset de `validate_for_deploy` pensado para correr en CADA guardado
    del grafo (no solo antes de deploy/resume) y terminar en el tab Logs
    (ver `workflows/viewsets/graph.py::WorkflowGraphView.put`) -- devuelve
    tanto los bloqueantes de siempre (`level: "error"`, los mismos que ya
    frenan un deploy) como avisos nuevos no bloqueantes (`level: "warning"`:
    param requerido vacío, nodo sin conectar). `validate_for_deploy` en sí
    NO cambia -- sigue devolviendo solo los errores, para no alterar el
    comportamiento de deploy()/resume().

    Trae nodos y edges UNA sola vez (antes: `validate_for_deploy` traía
    edges, y esta función volvía a traerlos aparte; nodos se traían por
    separado en cada una de las 3 sub-validaciones, 4 queries de nodos en
    total) y los reusa en las 4 llamadas de abajo -- ver el plan de perf."""
    nodes = list(graph.nodes.select_related("type").all())
    edges = list(graph.edges.select_related("source_node__type", "target_node__type").all())

    results: list[dict] = [
        {"level": "error", "message": msg} for msg in validate_for_deploy(graph, nodes=nodes, edges=edges)
    ]
    results.extend({"level": "warning", "message": msg} for msg in required_param_problems(graph, nodes))
    results.extend({"level": "warning", "message": msg} for msg in _orphan_node_warnings(graph, edges, nodes))
    return results
