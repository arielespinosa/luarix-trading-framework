from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.brokers.paper import PaperBroker
from app.core.models.market import Candle
from marketdata.services import get_recent_history
from workflows.execution.engine import WorkflowEngine
from workflows.execution.graph_utils import reachable_from, trigger_nodes
from workflows.models import (
    NodeExecutionLog,
    NodeExecutionLogStatus,
    WorkflowGraphStatus,
    WorkflowRunMode,
)
from workflows.viewsets.mixins import StrategyScopedMixin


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
    real."""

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

        # Reuse the graph's real, persisted `active_run` -- same field a
        # real deploy uses. Guaranteed `None` here (never set outside a real
        # deploy) unless a previous manual test already created one, in
        # which case that's exactly the accumulating context we want.
        run = graph.active_run
        if run is None:
            run = WorkflowEngine(graph).start_run(WorkflowRunMode.MANUAL)
            graph.active_run = run
            graph.save(update_fields=["active_run"])

        # `run` now persists across calls (it's no longer deleted at the end
        # of this request), so `NodeExecutionLog.objects.filter(run=run)`
        # would otherwise return every node log from every previous manual
        # test too -- capture what already exists first and only report
        # rows created by THIS execution.
        existing_log_ids = set(NodeExecutionLog.objects.filter(run=run).values_list("pk", flat=True))

        stop_at = request.data.get("stop_at") or node_client_id
        stop_at_node = None
        if stop_at != node_client_id:
            stop_at_node = graph.nodes.select_related("type").filter(client_id=stop_at).first()
            if stop_at_node is None:
                return Response({"error": f"stop_at node '{stop_at}' not found in the saved graph."}, status=404)

        engine = WorkflowEngine(graph)
        state = engine.execute(run, trigger_node, tick, df, broker=PaperBroker(), stop_at_pk=stop_at_node.pk if stop_at_node else target_node.pk)

        # Build response using NodeExecutionLog rows so we can include
        # the backend-generated timestamp (`tick_time`) for each node.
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
                # SKIPPED and any other statuses
                executed.setdefault(cid, {"status": "skipped", "time": ts})

        # Ensure any executed nodes that for some reason don't have a
        # NodeExecutionLog row are still reported (fallback to now).
        for pk, node in state.executed_nodes.items():
            cid = node.client_id
            if cid not in executed:
                result = state.node_outputs.get(pk)
                executed[cid] = {"status": "success", "output": result.output if result else None, "time": timezone.now().isoformat()}

        return Response({"executed": executed})
