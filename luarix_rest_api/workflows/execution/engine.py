from __future__ import annotations

from collections import defaultdict, deque

import pandas as pd
from app.brokers.base import Broker
from app.core.models.market import Candle
from django.utils import timezone

from workflows.execution import nodes  # noqa: F401  (puebla el registro de NodeExecutor)
from workflows.execution.graph_utils import reachable_from
from workflows.execution.registry import get_executor
from workflows.execution.types import ExecutionState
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

    def execute(self, run: WorkflowRun, trigger_node: WorkflowNode, tick: Candle, df: pd.DataFrame, broker: Broker | None = None) -> ExecutionState:
        """Una pasada: sub-red alcanzable desde `trigger_node`, sobre un `run`
        ya existente — muta `run.context_data` in-place (con su propio save
        al final) y agrega NodeExecutionLog. No crea ni cierra el WorkflowRun.
        `broker` (opcional) es el PaperBroker de un backtest — lo necesitan
        los nodos de ejecución (market-order/etc.) para colocar órdenes
        reales; en despliegues en vivo/dispatch manual todavía no aplica.
        Devuelve el ExecutionState de esta pasada (antes no devolvía nada;
        dispatch.py lo usa para persistir elementos SMC detectados, ver
        indicator_persistence.py — runner.py/paper_runner.py, backtest,
        siguen ignorando el retorno)."""
        state = ExecutionState(tick=tick, df=df, run=run, broker=broker)

        db_edges = list(self.graph.edges.all())
        reachable_pks = reachable_from(trigger_node.pk, db_edges)
        db_nodes = [
            node
            for node in self.graph.nodes.select_related("type").all()
            if node.pk in reachable_pks
        ]
        db_edges = [e for e in db_edges if e.source_node_id in reachable_pks and e.target_node_id in reachable_pks]

        ordered_nodes = self._topological_order(db_nodes, db_edges)
        nodes_by_pk = {node.pk: node for node in db_nodes}

        outgoing_by_source = defaultdict(list)
        for edge in db_edges:
            outgoing_by_source[edge.source_node_id].append(edge)

        for node in ordered_nodes:
            # Bypass real de "Disable node" (antes solo un estado visual del
            # cliente, nunca respetado acá) -- mismo camino de log que "no
            # hay executor registrado", el nodo simplemente no corre.
            if node.disabled:
                NodeExecutionLog.objects.create(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED, tick_time=tick.open_time
                )
                continue

            executor = get_executor(node.type_id)
            if executor is None:
                NodeExecutionLog.objects.create(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED, tick_time=tick.open_time
                )
                continue

            try:
                result = executor.execute(node, state)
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
                NodeExecutionLog.objects.create(
                    run=run, node=node, status=NodeExecutionLogStatus.FAILED, error_message=message, tick_time=tick.open_time
                )
                if halted:
                    break
                continue

            state.node_outputs[node.pk] = result
            state.executed_nodes[node.pk] = node
            NodeExecutionLog.objects.create(
                run=run, node=node, status=NodeExecutionLogStatus.SUCCESS,
                output=self._safe_output(result.output), tick_time=tick.open_time,
            )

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
        """Kahn's algorithm — mismo criterio que topologicalOrder() del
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
