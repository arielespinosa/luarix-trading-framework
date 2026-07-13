from __future__ import annotations

import pandas as pd
from app.core.models.market import Candle
from django.utils import timezone

from workflows.execution.engine import WorkflowEngine
from workflows.models import WorkflowGraph, WorkflowRunMode, WorkflowRunStatus


class WorkflowRunner:
    """Alimenta un WorkflowGraph con un histórico completo, vela a vela, sobre
    UN SOLO WorkflowRun (contexto acumulado de principio a fin) — la misma
    pieza que reusa backtesting (correr sobre datos pasados) y, más adelante,
    un listener en vivo (correr sobre velas del broker en tiempo real) reusará
    para el modo ON_CANDLE vía dispatch_candle."""

    def __init__(self, graph: WorkflowGraph):
        self.graph = graph
        self.engine = WorkflowEngine(graph)

    def run_backtest(self, history_df: pd.DataFrame, timeframe: str, warmup: int = 0):
        trigger_nodes = [
            node
            for node in self.graph.nodes.filter(type_id="on-candle")
            if str(node.config.get("timeframe", "")).lower() == timeframe.lower()
        ]
        if not trigger_nodes:
            raise ValueError(f"El grafo no tiene un nodo On Candle configurado para timeframe={timeframe!r}.")

        run = self.engine.start_run(WorkflowRunMode.BACKTEST)
        try:
            for i in range(warmup, len(history_df)):
                window = history_df.iloc[: i + 1]
                tick = Candle.from_dataframe_row(self.graph.strategy.symbol_id, timeframe, window.iloc[-1])
                for trigger in trigger_nodes:
                    self.engine.execute(run, trigger, tick, window)
        except Exception as exc:
            run.status = WorkflowRunStatus.FAILED
            run.error_message = str(exc)
            run.finished_at = timezone.now()
            run.save(update_fields=["status", "error_message", "finished_at"])
            raise

        self.engine.finish_run(run)
        return run
