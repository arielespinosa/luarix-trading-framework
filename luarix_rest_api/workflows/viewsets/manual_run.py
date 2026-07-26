from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.brokers.paper import PaperBroker
from app.core.models.market import Candle
from marketdata.services import get_recent_history
from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.execution.engine import WorkflowEngine
from workflows.execution.graph_utils import trigger_nodes
from workflows.execution.log_utils import curate_and_append_logs, summarize_log_entry
from workflows.models import WorkflowRun, WorkflowRunMode, WorkflowRunStatus
from workflows.viewsets.mixins import StrategyScopedMixin


class WorkflowManualRunView(StrategyScopedMixin, APIView):
    """Ejecuta el grafo UNA sola vez desde el nodo trigger más adecuado
    (manual-trigger si existe, on-candle como fallback). No despliega ni
    cambia el status del grafo -- corre en un WorkflowRun temporal que se
    cierra al final.

    Devuelve los nodos ejecutados y logs directamente en la respuesta HTTP
    para que el frontend los muestre inmediatamente sin depender del timing
    del WebSocket."""

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"error": "This strategy has no saved graph yet."}, status=422)

        triggers = list(trigger_nodes(graph))
        if not triggers:
            return Response({"error": "No trigger node found in the graph."}, status=422)

        trigger = next(
            (t for t in triggers if t.type_id == "manual-trigger"),
            triggers[0],
        )

        timeframe = trigger.config.get("timeframe") or "4h"
        symbol = graph.strategy.symbol_id
        # Filtrar por proveedor NO es opcional acá: `get_recent_history` sin
        # `provider` filtra solo por símbolo + timeframe, o sea que junta en
        # un mismo DataFrame las velas de TODAS las cuentas que hayan
        # guardado ese par. Con el mismo símbolo cacheado desde dos brokers
        # (caso real: 19.5k velas de 4h de binance + 200 de bitunix para
        # BTCUSDT) el resultado son timestamps duplicados intercalados, y
        # sobre eso corren los detectores que no llevan timeframe propio
        # (los Order Blocks leen `state.df` tal cual). Mismo criterio que ya
        # usaba `GetCandlesExecutor` vía `resolve_data_provider`.
        provider = (
            graph.data_broker_account.broker_id.lower()
            if graph.data_broker_account_id is not None
            else None
        )
        df = get_recent_history(symbol, timeframe, timezone.now(), provider=provider)
        if df.empty:
            return Response(
                {"error": f"No recent {timeframe} history for {symbol}. Deploy first or wait for live data."},
                status=422,
            )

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

        seed_context = dict(graph.active_run.context_data) if graph.active_run is not None else {}
        run = WorkflowRun.objects.create(
            graph=graph,
            run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING,
            started_at=timezone.now(),
            context_data=seed_context,
        )

        engine = WorkflowEngine(graph)
        broker = PaperBroker(initial_balance=graph.strategy.capital)
        broker.on_kline = lambda tick: None
        broker.on_candle(symbol=symbol, interval=timeframe, tick=df.iloc[-1])

        state = engine.execute(run, trigger, tick, df, broker=broker)

        # Single query for both executed dict AND logs list
        log_entries = list(run.node_logs.select_related("node").order_by("pk"))

        executed = {}
        logs = []
        for log_entry in log_entries:
            node = log_entry.node
            raw_output = log_entry.output if log_entry.status == "success" else None
            output = raw_output if isinstance(raw_output, (dict, list, str, int, float, bool, type(None))) else str(raw_output)

            executed[node.client_id] = {
                "type": node.type_id,
                "output": output,
                "status": log_entry.status,
            }

            broadcast_workflow_run_event(run.pk, "workflow_node", {
                "node_client_id": node.client_id,
                "node_type_id": node.type_id,
                "status": log_entry.status,
                "output": output,
                "tick_time": tick.open_time.isoformat(),
            })

            entry_time = log_entry.tick_time.isoformat() if log_entry.tick_time else timezone.now().isoformat()
            if log_entry.status == "success":
                level = "success"
                message = f"[{node.client_id}] {summarize_log_entry(node.type_id, log_entry.output)}"
            elif log_entry.status == "failed":
                level = "error"
                message = f"[{node.client_id}] {log_entry.error_message}"
            else:
                level = "info"
                reason = log_entry.error_message or log_entry.status
                message = f"[{node.client_id}] {node.type_id}: {reason}"
            logs.append({
                "id": f"{node.client_id}-{log_entry.pk}",
                "time": entry_time,
                "level": level,
                "message": message,
            })

        curate_and_append_logs(run, strategy, "logs")

        engine.finish_run(run)
        broadcast_workflow_run_event(run.pk, "workflow_status", {"status": "completed"})

        return Response({
            "run_id": run.pk,
            "tick_time": tick.open_time.isoformat(),
            "executed": executed,
            "logs": logs,
        })
