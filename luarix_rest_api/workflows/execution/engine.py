from __future__ import annotations

from collections import defaultdict, deque

import pandas as pd
from app.brokers.base import Broker
from app.core.models.market import Candle
from django.utils import timezone

from workflows.execution import nodes  # noqa: F401  (puebla el registro de NodeExecutor)
from workflows.execution.graph_utils import reachable_from
from workflows.execution.registry import get_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult, WorkflowHalt
from workflows.models import (
    NodeErrorPolicy,
    NodeExecutionLog,
    NodeExecutionLogStatus,
    WorkflowGraph,
    WorkflowNode,
    WorkflowRun,
    WorkflowRunStatus,
)


class WorkflowEngine:
    """Ejecuta la sub-red de un WorkflowGraph alcanzable desde UN trigger_node
    concreto (no el grafo completo — otras ramas/otros triggers del mismo
    grafo no se tocan, igual que n8n).

    `start_run`/`execute`/`finish_run` están separados a propósito: un
    WorkflowRun puede recibir MUCHAS pasadas de `execute()` a lo largo de su
    vida (una por vela, mientras el grafo está desplegado, o una por vela de
    un backtest completo — ver runner.py) y el contexto (`context_data`) debe
    acumularse entre pasadas, no resetearse en cada una."""

    def __init__(self, graph: WorkflowGraph):
        self.graph = graph

    def start_run(self, run_mode: str) -> WorkflowRun:
        return WorkflowRun.objects.create(
            graph=self.graph, run_mode=run_mode, status=WorkflowRunStatus.RUNNING, started_at=timezone.now()
        )

    def execute(
        self,
        run: WorkflowRun,
        trigger_node: WorkflowNode,
        tick: Candle,
        df: pd.DataFrame,
        broker: Broker | None = None,
        stop_at_pk: int | None = None,
        mode: str = "cascade",
        target_node_pk: int | None = None,
        edges: list | None = None,
    ) -> ExecutionState:
        """Una pasada sobre un `run` ya existente.

        `mode="cascade"`: sub-red alcanzable desde `trigger_node` (comportamiento
            histórico). `stop_at_pk` opcional trunca la lista (Execute Up To).
        `mode="single"`: ejecuta UN nodo (`target_node_pk`) reusando outputs
            cacheados de sus upstreams (Execute aislado para debug).
        `mode="up_to"`: igual que cascade, pero con truncado en stop_at_pk.

        Muta `run.context_data` in-place (con su propio save al final) y agrega
        NodeExecutionLog. No crea ni cierra el WorkflowRun. Los outputs de cada
        nodo ejecutado se guardan en `run.context_data["__cached_outputs__"]`
        (por client_id) para reuso en ejecuciones single posteriores.
        `edges` (opcional) — lista de `WorkflowEdge` ya traída por el
        caller (ej. `WorkflowNodeExecuteView`, que ya la necesita para
        resolver el trigger antes de llamar acá) — si se pasa, evita que
        `execute()` dispare su propia query idéntica (`self.graph.edges.all()`)
        por segunda vez en el mismo request. Ver el plan de perf.
        """
        state = ExecutionState(tick=tick, df=df, run=run, broker=broker)

        # ---- Build node lookups across the entire graph ----
        all_db_nodes = list(self.graph.nodes.select_related("type").all())
        all_db_edges = edges if edges is not None else list(self.graph.edges.all())
        nodes_by_client_id = {n.client_id: n for n in all_db_nodes}

        # ---- Pre-load cached outputs into state (all modes) ----
        cached = run.context_data.get("__cached_outputs__", {})
        for client_id, output in cached.items():
            node = nodes_by_client_id.get(client_id)
            if node is not None:
                state.node_outputs[node.pk] = NodeExecutionResult(output=output)
                state.executed_nodes[node.pk] = node

        # ---- Build ordered node list ----
        if mode == "single":
            if target_node_pk is None:
                raise ValueError("target_node_pk required for mode='single'")
            ordered_nodes = [n for n in all_db_nodes if n.pk == target_node_pk]
            if not ordered_nodes:
                raise ValueError(f"Target node pk={target_node_pk} not found in graph")
            db_nodes = all_db_nodes
            db_edges = all_db_edges
        else:
            reachable_pks = reachable_from(trigger_node.pk, all_db_edges)
            db_nodes = [n for n in all_db_nodes if n.pk in reachable_pks]
            db_edges = [e for e in all_db_edges if e.source_node_id in reachable_pks and e.target_node_id in reachable_pks]
            ordered_nodes = self._topological_order(db_nodes, db_edges)

            if mode == "up_to" and stop_at_pk is not None:
                for idx, n in enumerate(ordered_nodes):
                    if n.pk == stop_at_pk:
                        ordered_nodes = ordered_nodes[: idx + 1]
                        break

        nodes_by_pk = {n.pk: n for n in db_nodes}

        outgoing_by_source = defaultdict(list)
        for edge in db_edges:
            outgoing_by_source[edge.source_node_id].append(edge)

        # Se acumulan acá y se escriben con UN `bulk_create` al final del
        # loop (ver el plan de perf) en vez de un `.create()` por nodo --
        # nada lee estas filas hasta que `execute()` retorna del todo
        # (el único lugar que las consulta es el caller, después de este
        # método), así que no hace falta que cada una quede persistida al
        # instante.
        pending_logs: list[NodeExecutionLog] = []

        for node in ordered_nodes:
            # Branch pruning: nodos conectados a un gate booleano (cualquier
            # nodo cuyo NodeDefinition.outputs declare puertos "true"/"false"
            # -- IF/IF-ELSE, o cualquier nodo de riesgo tipo Max Filled
            # Operations) via un puerto que no coincide con el resultado del
            # gate se saltan. Si TODOS los incoming edges de un nodo vienen de
            # gates con puerto bloqueado, el nodo no corre (ni sus
            # descendientes, salvo que tengan otra ruta abierta).  Se pasan
            # db_edges (solo aristas del sub-grafo actual) en vez de
            # node.incoming_edges.all() (TODO el grafo) para no confundir
            # aristas de fuera de la sub-red alcanzable.
            if mode != "single" and self._should_skip_node(node, state, db_edges):
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message="Pruned by IF branch (no open path)", tick_time=tick.open_time,
                ))
                continue

            # Bypass real de "Disable node" (antes solo un estado visual del
            # cliente, nunca respetado acá) -- mismo camino de log que "no
            # hay executor registrado", el nodo simplemente no corre.
            if node.disabled:
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message="Node is disabled in graph", tick_time=tick.open_time,
                ))
                continue

            executor = get_executor(node.type_id)
            if executor is None:
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message=f"No executor registered for '{node.type_id}'", tick_time=tick.open_time,
                ))
                continue

            try:
                result = executor.execute(node, state)
            except WorkflowHalt:
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message="Workflow halted by Stop Workflow node.", tick_time=tick.open_time,
                ))
                break
            except Exception as exc:
                # `on_error="stop"` (nuevo default, antes el motor SIEMPRE
                # seguía en silencio) corta el resto de `ordered_nodes` para
                # esta pasada -- para un motor que coloca órdenes reales,
                # seguir tras el fallo de un nodo de riesgo/entrada es
                # peligroso. El aviso de "detenido" viaja en el mismo
                # error_message (curate_and_append_logs ya narra las filas
                # FAILED como entradas nivel "error" en el tab Logs, no hace
                # falta un mecanismo nuevo).
                halted = node.on_error != NodeErrorPolicy.CONTINUE
                message = str(exc)
                if halted:
                    message = f"{message} — execution halted, remaining nodes in this pass were not run."
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.FAILED, error_message=message, tick_time=tick.open_time
                ))
                if halted:
                    break
                continue

            state.node_outputs[node.pk] = result
            state.executed_nodes[node.pk] = node
            pending_logs.append(NodeExecutionLog(
                run=run, node=node, status=NodeExecutionLogStatus.SUCCESS,
                output=self._safe_output(result.output), tick_time=tick.open_time,
            ))

            if result.context_key:
                for edge in outgoing_by_source.get(node.pk, []):
                    target = nodes_by_pk.get(edge.target_node_id)
                    if target is not None and target.type_id == "context":
                        # Namespaced under "detectors" so it can't collide
                        # with user variables (see nodes/variables.py) or
                        # engine-internal bookkeeping (see context_ns.py) --
                        # all three used to share one flat top-level dict.
                        detectors = run.context_data.setdefault("detectors", {})
                        bucket = detectors.setdefault(result.context_key, [])
                        if isinstance(result.output, list):
                            bucket.extend(result.output)
                        else:
                            bucket.append(result.output)

        if pending_logs:
            NodeExecutionLog.objects.bulk_create(pending_logs)

        # ---- Save outputs to cache (by client_id, stable across syncs) ----
        cached = run.context_data.setdefault("__cached_outputs__", {})
        for pk, result in state.node_outputs.items():
            node = nodes_by_pk.get(pk)
            if node is not None:
                cached[node.client_id] = result.output

        run.save(update_fields=["context_data"])
        return state

    def finish_run(self, run: WorkflowRun) -> None:
        run.status = WorkflowRunStatus.SUCCESS
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at"])

    @staticmethod
    def _safe_output(output):
        # Los NodeExecutor devuelven estructuras ya JSON-seguras (dict/list/
        # escalares) — no se intenta serializar objetos Python arbitrarios.
        return output if isinstance(output, (dict, list, str, int, float, bool, type(None))) else str(output)

    @staticmethod
    def _topological_order(db_nodes, db_edges):
        """Kahn's algorithm -- mismo criterio que topologicalOrder() del
        frontend (lib/builder-graph-ops.ts), aplicado sobre WorkflowNode.pk."""
        in_degree = {node.pk: 0 for node in db_nodes}
        adjacency = defaultdict(list)
        for edge in db_edges:
            if edge.source_node_id in in_degree and edge.target_node_id in in_degree:
                adjacency[edge.source_node_id].append(edge.target_node_id)
                in_degree[edge.target_node_id] += 1

        nodes_by_pk = {node.pk: node for node in db_nodes}
        queue = deque(pk for pk, degree in in_degree.items() if degree == 0)
        order = []

        while queue:
            pk = queue.popleft()
            order.append(nodes_by_pk[pk])
            for neighbor in adjacency[pk]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        return order

    @staticmethod
    def _should_skip_node(node, state: ExecutionState, db_edges: list | None = None) -> bool:
        """Branch pruning para gates booleanos: un nodo se salta si TODOS sus
        incoming edges vienen de gates (cualquier nodo cuyo NodeDefinition.
        outputs declare AMBOS puertos "true"/"false" -- hoy IF/IF-ELSE y Max
        Filled Operations, y cualquier futuro nodo de dos puertos sin tocar
        este archivo) cuyo source_port no coincide con el resultado del gate
        (True -> puerto "true", False -> puerto "false").

        Si un nodo tiene al menos UN incoming edge de:
        - un nodo que NO es un gate booleano de dos puertos, o
        - un gate cuyo puerto coincide con su resultado,
        el nodo SÍ se ejecuta (path abierto).

        Trigger nodes (sin incoming edges) siempre corren.

        `db_edges` es la lista de aristas del sub-grafo actual (alcanzable
        desde el trigger) -- si se pasa (siempre, desde `execute()`), se
        filtra en memoria en vez de disparar una query propia por nodo
        (`node.incoming_edges.all()`, un N+1 real sobre la cascada completa
        -- ver el plan de perf). Solo se cae a la query cuando se llama sin
        `db_edges` (ningún caller real hoy).
        """
        if db_edges is not None:
            edges = [e for e in db_edges if e.target_node_id == node.pk]
            if not edges:
                return False
        else:
            all_edges = list(node.incoming_edges.all())
            if not all_edges:
                return False
            edges = all_edges

        for edge in edges:
            source_node = state.executed_nodes.get(edge.source_node_id)
            if source_node is None:
                # Si no se ejecutó, no podemos saber su puerto → no bloquea
                continue
            source_ports = {p["id"] for p in source_node.type.outputs}
            is_boolean_gate = "true" in source_ports and "false" in source_ports
            if not is_boolean_gate:
                # Incoming de nodo no-gate = path abierto siempre
                return False
            source_output = state.node_outputs.get(edge.source_node_id)
            if source_output is None:
                continue
            output = source_output.output
            gate_result = output.get("result") if isinstance(output, dict) else None
            if gate_result is None:
                return False
            # Si el puerto coincide con el resultado, hay path abierto
            if (gate_result and edge.source_port == "true") or (not gate_result and edge.source_port == "false"):
                return False

        # No encontramos ningún path abierto → skip (pruning conservador)
        return True
