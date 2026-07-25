import pandas as pd
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.brokers.paper import PaperBroker
from app.core.models.market import Candle
from core.choices import TIMEFRAME_PANDAS_FREQ
from marketdata.services import ensure_coverage, get_recent_history
from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.execution.compile import compile_strategy
from workflows.execution.engine import WorkflowEngine
from workflows.execution.graph_utils import reachable_from, trigger_nodes
from workflows.execution.live_manager import connected_broker_subnode, resolve_broker_account_for_on_candle
from workflows.execution.paperbroker_sim import execution_broker_for as paperbroker_execution_broker_for
from workflows.execution.paperbroker_sim import sim_time as paperbroker_sim_time
from workflows.models import (
    NodeExecutionLog,
    NodeExecutionLogStatus,
    WorkflowGraphStatus,
    WorkflowRunMode,
)
from workflows.viewsets.mixins import StrategyScopedMixin

# Ventana de lookback para compile_strategy en modo draft (opt-in, ver
# "compile" abajo) -- mismas 500 velas "recientes" que el resto del sistema
# ya usa como lookback por defecto (`get_recent_history`'s default `limit`),
# medidas en el timeframe del propio trigger. Aplica como UNA sola ventana
# de tiempo a TODAS las necesidades de velas del grafo (no una por
# timeframe) -- simplificación deliberada, ver `compile_strategy`.
_COMPILE_LOOKBACK_CANDLES = 500

# How far back to look when topping up the candle cache before a single-node
# Execute on "On Candle" -- just enough to guarantee the latest closed candle
# is present (ensure_coverage only fetches what's actually missing), not a
# full historical backfill on every click.
_EXECUTE_COVERAGE_LOOKBACK_CANDLES = 3


class WorkflowNodeExecuteView(StrategyScopedMixin, APIView):
    """"Execute" real de un nodo individual desde el builder -- corre el
    motor REAL (`WorkflowEngine`), no un mock del lado del cliente. Solo
    permitido mientras el grafo está en `draft`: reusa/crea el `active_run`
    real del grafo (mismo campo que usa un deploy real) y las escrituras de
    contexto (`Set Variable`, etc.) SÍ persisten y se acumulan entre
    corridas manuales -- ya no es un sandbox desechable. Para probar nodos
    hay que parar el despliegue primero (`stop()`); mientras esté `live`/
    `paused` este endpoint devuelve 409 y no ejecuta nada, así nunca hay
    dos cosas escribiendo en el mismo `active_run` a la vez. Ver
    `workflows/execution/lifecycle.py::_deploy_or_resume` para cómo un
    Deploy real después de haber probado nodos en draft sigue disparando
    "On Start" correctamente. Siempre ejecuta contra un `PaperBroker`
    nuevo, nunca el broker real configurado para el grafo -- un click de
    "Execute" para inspeccionar un nodo no debe poder colocar una orden
    real. Para un trigger "On Candle" sí resuelve y consulta el broker de
    DATOS real conectado (`resolve_broker_account_for_on_candle`, misma
    función que usa un despliegue en vivo) -- trae el último candle YA
    CERRADO de ese broker específico, sin bloquear esperando el próximo
    cierre en tiempo real. EXCEPCIÓN: si el sub-nodo conectado es
    `paperbroker` (simulación de fecha, NO backtesting -- sigue siendo este
    mismo `WorkflowRun`/Execute, solo con una referencia de tiempo distinta),
    no hace falta ninguna `BrokerAccount` real -- lee datos cacheados (por
    defecto Binance, sin filtrar) hasta un cursor de tiempo simulado que
    arranca en `start_date` y avanza un candle por click, y ejecuta las
    órdenes contra un `PaperBroker` que persiste entre clicks (en vez de uno
    nuevo y desechable en cada click) para que fills/OCO sobrevivan de un
    click al siguiente -- ver `workflows/execution/paperbroker_sim.py`."""

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id, node_client_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"error": "This strategy has no saved graph yet."}, status=422)

        if graph.status != WorkflowGraphStatus.DRAFT:
            return Response(
                {"error": "Stop the deployment before testing nodes -- the strategy is currently live/paused."},
                status=409,
            )

        mode = request.data.get("mode", "cascade")
        target_node = graph.nodes.select_related("type").filter(client_id=node_client_id).first()
        if target_node is None:
            return Response({"error": "Node not found in the saved graph."}, status=404)

        edges = list(graph.edges.all())
        trigger_node = None
        if mode == "single":
            triggers = trigger_nodes(graph)
            trigger_node = triggers[0] if triggers else None
        else:
            for trigger in trigger_nodes(graph):
                if target_node.pk in reachable_from(trigger.pk, edges):
                    trigger_node = trigger
                    break
        if trigger_node is None:
            msg = "No trigger node found in the graph." if mode == "single" else "This node isn't connected to any trigger yet."
            return Response({"error": msg}, status=422)

        timeframe = trigger_node.config.get("timeframe") or "4h"
        symbol = graph.strategy.symbol_id

        # Reuse the graph's real, persisted `active_run` -- same field a
        # real deploy uses. Guaranteed `None` here (never set outside a real
        # deploy) unless a previous manual test already created one, in
        # which case that's exactly the accumulating context we want.
        # Fetched BEFORE resolving the broker/history below because the
        # `paperbroker` branch needs it -- its simulated-time cursor lives
        # in `run.context_data`.
        run = graph.active_run
        if run is None:
            run = WorkflowEngine(graph).start_run(WorkflowRunMode.MANUAL)
            graph.active_run = run
            graph.save(update_fields=["active_run"])

        # `compile` is opt-in for draft (unlike Backtest/Deploy, which
        # always compile) -- a quick test click doesn't necessarily need
        # the overhead of validating every node + bulk-fetching candle
        # coverage for the whole graph every time. The frontend asks the
        # user first (AlertDialog) and only sends `compile: true` when they
        # choose "Compilar y ejecutar". `compile: false`/absent -> the rest
        # of this view behaves EXACTLY as before (its own on-candle-only
        # broker resolution + `ensure_coverage` below, untouched).
        if request.data.get("compile"):
            now = timezone.now()
            lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[timeframe]) * _COMPILE_LOOKBACK_CANDLES
            compile_result = compile_strategy(
                graph,
                WorkflowRunMode.MANUAL,
                start=now - lookback,
                end=now,
                on_progress=lambda step, status, message=None: broadcast_workflow_run_event(
                    run.pk, "workflow_compile", {"step": step, "status": status, "message": message}
                ),
            )
            if not compile_result.ok:
                return Response({"error": "; ".join(compile_result.errors), "errors": compile_result.errors}, status=422)

        # "On Candle" is only genuinely testable through whichever real
        # Broker sub-node is actually wired to it -- reuses the SAME
        # resolution `LiveFeedManager` already uses for real live
        # deployments (`resolve_broker_account_for_on_candle`), so Execute
        # behaves identically to a live run: Binance connected -> Binance's
        # own latest candle, Bitunix -> Bitunix's. Previously this always
        # read `get_recent_history(..., provider=None)` -- whatever was
        # cached for ANY provider -- so which broker sub-node was attached
        # never actually mattered.
        provider = None
        reference_time = timezone.now()
        is_paperbroker = False
        if trigger_node.type_id == "on-candle":
            subnode = connected_broker_subnode(trigger_node)
            if subnode is not None and subnode.type_id == "paperbroker":
                is_paperbroker = True
                start_date_str = subnode.config.get("start_date")
                if not start_date_str:
                    return Response(
                        {
                            "error": "This Paper broker sub-node needs a Start date before testing -- "
                            "set one to simulate trading forward from that date."
                        },
                        status=422,
                    )
                reference_time = paperbroker_sim_time(run, start_date_str, timeframe)
                # provider stays None -- same "Binance by default" cached
                # data every other unfiltered lookup already used before
                # Part 1, left as-is; no `ensure_coverage` call either
                # (mirrors `ensure_coverage`'s own PAPER-account exception:
                # there's no real broker to fetch fresh candles from, data
                # is assumed to already be cached).
            else:
                account = resolve_broker_account_for_on_candle(trigger_node, graph)
                if account is None:
                    return Response(
                        {
                            "error": "This On Candle node has no Broker sub-node connected (or its account "
                            "has no active credentials) -- attach one (Binance, Bitunix, Paper broker...) "
                            "before testing it."
                        },
                        status=422,
                    )
                provider = account.broker_id.lower()
                lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[timeframe]) * _EXECUTE_COVERAGE_LOOKBACK_CANDLES
                ensure_coverage(account, symbol, timeframe, reference_time - lookback, reference_time)

        df = get_recent_history(symbol, timeframe, reference_time, provider=provider)
        if df.empty:
            return Response({"error": f"No recent {timeframe} history available for {symbol}."}, status=422)

        last_row = df.iloc[-1]
        tick = Candle(
            symbol=symbol,
            timeframe=timeframe,
            open_time=last_row["date"] if "date" in df.columns else df.index[-1],
            open=float(last_row["open"]),
            high=float(last_row["high"]),
            low=float(last_row["low"]),
            close=float(last_row["close"]),
            volume=float(last_row.get("volume", 0) or 0),
        )

        # `run` now persists across calls (it's no longer deleted at the end
        # of this request), so `NodeExecutionLog.objects.filter(run=run)`
        # would otherwise return every node log from every previous manual
        # test too -- capture what already exists first and only report
        # rows created by THIS execution.
        existing_log_ids = set(NodeExecutionLog.objects.filter(run=run).values_list("pk", flat=True))

        # No `stop_at` sent -> run the FULL reachable cascade (`stop_at_pk`
        # stays `None`, the engine doesn't truncate at all). This is
        # "Execute Cascade"'s whole point -- the previous version of this
        # line defaulted `stop_at` to `node_client_id` whenever it was
        # absent, which made `stop_at_pk` always equal the clicked node and
        # silently truncated every cascade run down to just that one node
        # (confirmed live: 3-node cascade produced only 1 log row). Only
        # truncate when a real `stop_at` is explicitly provided (the
        # separate "Execute" context-menu action, `builder.execute(id)` in
        # `flow-node.tsx`, which passes its own node id as `stop_at`).
        stop_at = request.data.get("stop_at")
        stop_at_node = None
        if stop_at:
            stop_at_node = graph.nodes.select_related("type").filter(client_id=stop_at).first()
            if stop_at_node is None:
                return Response({"error": f"stop_at node '{stop_at}' not found in the saved graph."}, status=404)

        if is_paperbroker:
            # Persistent across clicks (`paperbroker_sim.py`) -- otherwise
            # simulated fills/OCO from a previous click would vanish before
            # the "next" simulated candle sees them.
            broker = paperbroker_execution_broker_for(run, graph.strategy.capital)
        else:
            # Always a fresh, disposable PaperBroker for every other
            # trigger -- a plain "Execute" to inspect a node must never be
            # able to place a real order or accumulate simulated state
            # across clicks when the user isn't deliberately time-traveling.
            broker = PaperBroker()

        engine = WorkflowEngine(graph)
        state = engine.execute(run, trigger_node, tick, df, broker=broker, stop_at_pk=stop_at_node.pk if stop_at_node else None, edges=edges, mode=mode, target_node_pk=target_node.pk if mode == "single" else None)

        # Build response using NodeExecutionLog rows so we can include
        # the backend-generated timestamp (`tick_time`) for each node.
        # Deliberately NOT falling back to `state.executed_nodes` here
        # (removed): the engine now pre-loads cached node outputs into
        # `state.executed_nodes` for `_should_skip_node`, so iterating it
        # would include stale cached results from previous passes.
        executed: dict[str, dict] = {}
        logs = NodeExecutionLog.objects.filter(run=run).exclude(pk__in=existing_log_ids).select_related("node")
        for log in logs:
            cid = log.node.client_id
            ts = log.tick_time.isoformat() if getattr(log, "tick_time", None) else timezone.now().isoformat()
            if log.status == NodeExecutionLogStatus.SUCCESS:
                result = state.node_outputs.get(log.node.pk)
                executed[cid] = {"status": "success", "output": result.output if result else None, "time": ts}
            elif log.status == NodeExecutionLogStatus.FAILED:
                executed[cid] = {"status": "failed", "error": log.error_message, "time": ts}
            else:
                # SKIPPED and any other statuses — include error_message so
                # the frontend can show WHY it was skipped.
                executed[cid] = {"status": "skipped", "error": log.error_message, "time": ts}

        return Response({"executed": executed})
