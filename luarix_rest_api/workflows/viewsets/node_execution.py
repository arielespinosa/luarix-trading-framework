from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.brokers.paper import PaperBroker
from app.core.models.market import Candle
from marketdata.services import get_recent_history
from workflows.execution.engine import WorkflowEngine
from workflows.execution.graph_utils import reachable_from, trigger_nodes
from workflows.models import NodeExecutionLog, NodeExecutionLogStatus, WorkflowRun, WorkflowRunMode, WorkflowRunStatus
from workflows.viewsets.mixins import StrategyScopedMixin


class WorkflowNodeExecuteView(StrategyScopedMixin, APIView):
    """"Execute" real de un nodo individual desde el builder (ver plan Parte
    G) -- corre el motor REAL (`WorkflowEngine`), no un mock del lado del
    cliente. Sandbox aislado: crea un `WorkflowRun` efímero cuyo
    `context_data` inicial es una COPIA (nunca la referencia) del
    `active_run` real si existe, así que lecturas de contexto (`Get
    Variable`, etc.) ven datos realistas -- pero ninguna escritura de esta
    prueba se propaga al run real, y el run efímero se BORRA al final, cero
    rastro persistente. Siempre ejecuta contra un `PaperBroker` nuevo, nunca
    el broker real configurado para el grafo, sin importar qué tan avanzado
    esté el despliegue -- un click de "Execute" para inspeccionar un nodo no
    debe poder colocar una orden real."""

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id, node_client_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"error": "This strategy has no saved graph yet."}, status=422)

        target_node = graph.nodes.select_related("type").filter(client_id=node_client_id).first()
        if target_node is None:
            return Response({"error": "Node not found in the saved graph."}, status=404)

        edges = list(graph.edges.all())
        trigger_node = None
        for trigger in trigger_nodes(graph):
            if target_node.pk in reachable_from(trigger.pk, edges):
                trigger_node = trigger
                break
        if trigger_node is None:
            return Response({"error": "This node isn't connected to any trigger yet."}, status=422)

        timeframe = trigger_node.config.get("timeframe") or "4h"
        symbol = graph.strategy.symbol_id
        df = get_recent_history(symbol, timeframe, timezone.now())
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

        seed_context = dict(graph.active_run.context_data) if graph.active_run is not None else {}
        sandbox_run = WorkflowRun.objects.create(
            graph=graph,
            run_mode=WorkflowRunMode.MANUAL,
            status=WorkflowRunStatus.RUNNING,
            started_at=timezone.now(),
            context_data=seed_context,
        )
        try:
            engine = WorkflowEngine(graph)
            state = engine.execute(sandbox_run, trigger_node, tick, df, broker=PaperBroker())

            # Build response using NodeExecutionLog rows so we can include
            # the backend-generated timestamp (`tick_time`) for each node.
            executed: dict[str, dict] = {}
            logs = NodeExecutionLog.objects.filter(run=sandbox_run).select_related("node")
            for log in logs:
                cid = log.node.client_id
                ts = log.tick_time.isoformat() if getattr(log, "tick_time", None) else timezone.now().isoformat()
                if log.status == NodeExecutionLogStatus.SUCCESS:
                    result = state.node_outputs.get(log.node.pk)
                    executed[cid] = {"status": "success", "output": result.output if result else None, "time": ts}
                elif log.status == NodeExecutionLogStatus.FAILED:
                    executed[cid] = {"status": "failed", "error": log.error_message, "time": ts}
                else:
                    # SKIPPED and any other statuses
                    executed.setdefault(cid, {"status": "skipped", "time": ts})

            # Ensure any executed nodes that for some reason don't have a
            # NodeExecutionLog row are still reported (fallback to now).
            for pk, node in state.executed_nodes.items():
                cid = node.client_id
                if cid not in executed:
                    result = state.node_outputs.get(pk)
                    executed[cid] = {"status": "success", "output": result.output if result else None, "time": timezone.now().isoformat()}
        finally:
            sandbox_run.delete()

        return Response({"executed": executed})
