from __future__ import annotations

from datetime import datetime

import pandas as pd
from app.brokers.paper import PaperBroker
from app.core.models.market import Candle
from django.utils import timezone
from marketdata.services import get_recent_history

from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.execution.engine import WorkflowEngine
from workflows.execution.execution_report_bridge import handle_execution_report
from workflows.execution.indicator_persistence import persist_smc_elements
from workflows.execution.log_utils import curate_and_append_logs
from workflows.execution.operations_snapshot import sync_operations_snapshot
from workflows.execution.types import ExecutionState
from workflows.models import WorkflowGraph, WorkflowGraphStatus, WorkflowRun, WorkflowRunMode

# Local copy of live_manager.py's own constant -- not imported from there to
# avoid a circular import (live_manager.py imports dispatch_candle from this
# module already).
_ON_START_LOOKBACK_CANDLES = 500

# Un PaperBroker por grafo LIVE, con vida igual de larga que el proceso que
# corre `dispatch_candle` (ver workflows/execution/live_manager.py) — así el
# balance/las órdenes pendientes persisten de una vela a la siguiente, igual
# que `PaperBacktestRunner` mantiene UNA instancia propia durante toda la
# corrida (ver backtesting/execution/paper_runner.py). `discard_execution_broker`
# lo limpia en `stop()` (workflows/execution/lifecycle.py) para que un deploy()
# posterior arranque con contexto/balance nuevos, igual que `active_run`.
_live_paper_brokers: dict[int, PaperBroker] = {}


def _execution_broker_for(graph: WorkflowGraph) -> PaperBroker:
    broker = _live_paper_brokers.get(graph.pk)
    if broker is None:
        broker = PaperBroker(initial_balance=graph.strategy.capital)
        broker.on_kline = lambda tick: None
        # ANTES esto no se enganchaba en absoluto -- una entrada llenada en
        # vivo nunca recibía su OCO (ni, ahora, su TP/SL independiente)
        # automáticamente (bug real, documentado en el plan de "Trade:
        # Entry+TP+SL"). `graph.active_run` no cambia durante un despliegue
        # (mismo supuesto que ya hace el resto de este archivo), así que
        # cerrar sobre `graph` acá es seguro.
        broker.on_execution_report = lambda report: handle_execution_report(graph.active_run, broker, report)
        _live_paper_brokers[graph.pk] = broker
    return broker


def discard_execution_broker(graph_id: int) -> None:
    """Llamado por `lifecycle.py::stop()` — el próximo `deploy()` de este
    grafo debe arrancar con un `PaperBroker` nuevo (balance inicial, sin
    órdenes pendientes), igual que arranca con un `active_run` nuevo."""
    _live_paper_brokers.pop(graph_id, None)


def _broadcast_node_events(run_id: int, state: ExecutionState, tick: Candle) -> None:
    """Un evento por nodo ejecutado con éxito en esta pasada — mismo shape
    que `backtesting/execution/paper_runner.py::_send_node_events` emite
    para que el frontend reutilice el mismo `applyNodeEvent`/`describeEvent`
    (pulso visual del nodo activo en el canvas, ver flow-node.tsx)."""
    for node in state.executed_nodes.values():
        result = state.node_outputs.get(node.pk)
        raw_output = result.output if result else None
        output = raw_output if isinstance(raw_output, (dict, list, str, int, float, bool, type(None))) else str(raw_output)
        broadcast_workflow_run_event(run_id, "workflow_node", {
            "node_client_id": node.client_id,
            "node_type_id": node.type_id,
            "status": "success",
            "output": output,
            "tick_time": tick.open_time.isoformat(),
            "time": tick.open_time.isoformat(),
        })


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


def dispatch_on_start(
    graph: WorkflowGraph, run: WorkflowRun, as_of: datetime | None = None, symbol: str | None = None,
) -> None:
    """Dispara el nodo "On Start" del grafo (si existe) UNA sola vez -- llamado
    desde `lifecycle.py::_deploy_or_resume` solo en la rama que crea un
    `active_run` NUEVO (deploy fresco tras un stop(), o el primer deploy),
    nunca en un resume() que reusa uno existente (eso es "continuar", no
    "arrancar" de nuevo); y también desde `backtesting/execution/paper_runner.py`
    una sola vez al arrancar la corrida, para que "On Start" tenga el MISMO
    comportamiento en vivo y en backtest (antes solo se disparaba en vivo --
    cualquier nodo colgado de On Start nunca corría en un backtest).

    `as_of` es el punto de referencia para "historial reciente": en vivo, no
    se pasa (usa `timezone.now()` -- "ahora" es lo único que tiene sentido
    para un deploy real); en backtest, el llamador pasa `run.start_time` para
    que On Start vea el mundo tal como estaba al inicio del período de
    prueba, no la fecha real de hoy.

    A diferencia de `dispatch_candle`/`dispatch_manual`, no hay una vela real
    que dispare este pase -- se resuelve una reciente solo para satisfacer la
    firma de `engine.execute` (tick/df); `OnStartExecutor` no lee ninguno de
    los dos, es un trigger sin payload propio como `ManualTriggerExecutor`.
    Si todavía no hay velas para este símbolo (estrategia nueva sin historia
    cargada aún), no bloquea al llamador -- simplemente no dispara esta vez."""
    trigger = graph.nodes.filter(type_id="on-start").first()
    if trigger is None:
        return

    timeframe = "1h"
    on_candle = graph.nodes.filter(type_id="on-candle").first()
    if on_candle is not None and on_candle.config.get("timeframe"):
        timeframe = str(on_candle.config["timeframe"])

    reference_time = as_of or timezone.now()
    # `symbol`, si se pasa, es el par de la corrida -- un backtest puede correr
    # sobre otro activo distinto al de la estrategia (ver
    # `nodes/_shared.py::run_symbol`). Sin esto, On Start vería el par de la
    # estrategia y el resto de la corrida otro: dos mercados en la misma pasada.
    simbolo = symbol or graph.strategy.symbol_id
    df = get_recent_history(
        simbolo, timeframe, upto=reference_time, limit=_ON_START_LOOKBACK_CANDLES,
    )
    if df.empty:
        return

    last = df.iloc[-1]
    tick = Candle(
        symbol=simbolo,
        timeframe=timeframe,
        open_time=last["date"],
        open=float(last["open"]),
        high=float(last["high"]),
        low=float(last["low"]),
        close=float(last["close"]),
        volume=float(last["volume"]),
        close_time=last.get("close_time"),
    )

    engine = WorkflowEngine(graph)
    state = engine.execute(run, trigger, tick, df)
    persist_smc_elements(run, state, owner=graph.strategy.owner)
    curate_and_append_logs(run, graph.strategy, "logs")


def dispatch_candle(tick: Candle, df: pd.DataFrame) -> list[WorkflowRun]:
    """Busca todos los WorkflowGraph en status=LIVE con un nodo "On Candle"
    cuyo symbol (vía graph.strategy.symbol) y timeframe coincidan con el tick
    recibido, y ejecuta cada uno sobre su `active_run` (mismo contexto
    acumulado a lo largo de todo el despliegue, no uno nuevo por vela). El
    timeframe se normaliza a minúscula por robustez (el fixture del catálogo
    ya usa el mismo casing que TimeframeChoices, pero un WorkflowNode.config
    guardado antes de esa corrección podría traer "1D"/"1W").

    Cada grafo ejecuta con su propio `PaperBroker` persistente
    (`_execution_broker_for`) — mismo comportamiento que un backtest, la
    única diferencia real es la fuente de las velas (aquí: en vivo, vía
    `workflows/execution/live_manager.py`)."""
    runs: list[WorkflowRun] = []
    candidates = WorkflowGraph.objects.filter(
        status=WorkflowGraphStatus.LIVE, strategy__symbol=tick.symbol
    ).prefetch_related("nodes")

    for graph in candidates:
        matching_nodes = [
            node
            for node in graph.nodes.filter(type_id="on-candle")
            if str(node.config.get("timeframe", "")).lower() == tick.timeframe.lower()
        ]
        if not matching_nodes:
            continue

        engine = WorkflowEngine(graph)
        broker = _execution_broker_for(graph)
        broker.on_candle(symbol=tick.symbol, interval=tick.timeframe, tick=df.iloc[-1])

        for node in matching_nodes:
            # Un grafo DESPLEGADO opera de verdad: si su sub-nodo Broker
            # apunta a una cuenta real, las órdenes van al exchange.
            state = engine.execute(graph.active_run, node, tick, df, broker=broker,
                                   allow_real_broker=True)
            persist_smc_elements(graph.active_run, state, owner=graph.strategy.owner)
            curate_and_append_logs(graph.active_run, graph.strategy, "logs")
            _broadcast_node_events(graph.active_run_id, state, tick)
            runs.append(graph.active_run)

        # Después de resolver los fills de esta vela (`on_candle`) Y de que
        # los nodos de ejecución hayan podido colocar órdenes nuevas — el
        # snapshot más actualizado posible para el tab "Operations".
        sync_operations_snapshot(graph.active_run, broker)

    return runs
