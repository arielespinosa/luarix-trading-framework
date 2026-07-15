from __future__ import annotations

import pandas as pd
from app.core.models.market import Candle

from workflows.execution.engine import WorkflowEngine
from workflows.execution.indicator_persistence import persist_smc_elements
from workflows.execution.log_utils import curate_and_append_logs
from workflows.models import WorkflowGraph, WorkflowGraphStatus, WorkflowRun, WorkflowRunMode


def dispatch_manual(graph: WorkflowGraph, tick: Candle, df: pd.DataFrame) -> WorkflowRun:
    """Corre la sub-red del nodo "Manual Trigger" del grafo. A diferencia de
    `dispatch_candle`, ignora `graph.status` a propósito — permite probar un
    grafo en draft antes de desplegarlo. Si el grafo está live/paused, reusa
    su `active_run` (el disparo manual ve/contribuye al mismo contexto
    acumulado); si no, es una corrida suelta que se abre y se cierra sola."""
    trigger = graph.nodes.filter(type_id="manual-trigger").first()
    if trigger is None:
        raise ValueError("El grafo no tiene un nodo Manual Trigger.")

    engine = WorkflowEngine(graph)
    run = graph.active_run or engine.start_run(WorkflowRunMode.MANUAL)
    state = engine.execute(run, trigger, tick, df)
    persist_smc_elements(run, state, owner=graph.strategy.owner)
    curate_and_append_logs(run, graph.strategy, "logs")
    if graph.active_run_id is None:
        engine.finish_run(run)
    return run


def dispatch_candle(tick: Candle, df: pd.DataFrame) -> list[WorkflowRun]:
    """Busca todos los WorkflowGraph en status=LIVE con un nodo "On Candle"
    cuyo symbol (vía graph.strategy.symbol) y timeframe coincidan con el tick
    recibido, y ejecuta cada uno sobre su `active_run` (mismo contexto
    acumulado a lo largo de todo el despliegue, no uno nuevo por vela). El
    timeframe se normaliza a minúscula por robustez (el fixture del catálogo
    ya usa el mismo casing que TimeframeChoices, pero un WorkflowNode.config
    guardado antes de esa corrección podría traer "1D"/"1W")."""
    runs: list[WorkflowRun] = []
    candidates = WorkflowGraph.objects.filter(
        status=WorkflowGraphStatus.LIVE, strategy__symbol=tick.symbol
    ).prefetch_related("nodes")

    for graph in candidates:
        engine = WorkflowEngine(graph)
        for node in graph.nodes.filter(type_id="on-candle"):
            configured_timeframe = str(node.config.get("timeframe", "")).lower()
            if configured_timeframe == tick.timeframe.lower():
                state = engine.execute(graph.active_run, node, tick, df)
                persist_smc_elements(graph.active_run, state, owner=graph.strategy.owner)
                curate_and_append_logs(graph.active_run, graph.strategy, "logs")
                runs.append(graph.active_run)

    return runs
