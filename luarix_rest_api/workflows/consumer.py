import json

from channels.generic.websocket import AsyncWebsocketConsumer


class WorkflowRunConsumer(AsyncWebsocketConsumer):
    """Streaming en vivo de un `WorkflowRun` desplegado — mismo patrón que
    `backtesting/consumer.py::BacktestConsumer`, un grupo por run
    (`workflow_run_{run_id}`) y un handler por tipo de evento. Los eventos
    los emite `workflows/execution/broadcast.py::broadcast_workflow_run_event`,
    llamado desde `dispatch.py` (nodos ejecutados) y `log_utils.py` (logs).

    Al conectarse, el consumer hidrata al cliente con el estado actual:
    logs históricos de `Strategy.logs`, snapshot de operaciones del
    `PaperBroker`, y el status del grafo — así una recarga de página
    restaura la vista completa sin perder datos."""

    async def connect(self):
        self.run_id = self.scope["url_route"]["kwargs"]["run_id"]
        self.group_name = f"workflow_run_{self.run_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        # Hidratar al cliente con datos históricos
        await self._send_initial_snapshot()

    async def _send_initial_snapshot(self):
        """Envía logs históricos + operaciones + status al cliente recién
        conectado — cubre recargas de página y reconexiones."""
        from workflows.models import WorkflowRun, WorkflowGraphStatus

        try:
            run = await WorkflowRun.objects.select_related("graph", "graph__strategy").aget(pk=self.run_id)
        except WorkflowRun.DoesNotExist:
            return

        graph = run.graph

        # 1) Logs históricos de Strategy.logs
        strategy = graph.strategy
        if strategy.logs:
            await self.send(text_data=json.dumps({
                "type": "initial_logs",
                "entries": strategy.logs,
            }))

        # 2) Snapshot de operaciones del PaperBroker
        await self.send(text_data=json.dumps({
            "type": "operations",
            "pending_orders": run.pending_orders,
            "open_positions": run.open_positions,
            "closed_trades": run.closed_trades,
        }))

        # 3) Status actual del grafo
        status_map = {
            WorkflowGraphStatus.LIVE: "live",
            WorkflowGraphStatus.PAUSED: "paused",
            WorkflowGraphStatus.DRAFT: "draft",
        }
        await self.send(text_data=json.dumps({
            "type": "status",
            "status": status_map.get(graph.status, "draft"),
        }))

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def workflow_log(self, event):
        await self.send(text_data=json.dumps({"type": "log", **event["data"]}))

    async def workflow_node(self, event):
        await self.send(text_data=json.dumps({"type": "node", **event["data"]}))

    async def workflow_status(self, event):
        await self.send(text_data=json.dumps({"type": "status", **event["data"]}))

    async def workflow_operations(self, event):
        await self.send(text_data=json.dumps({"type": "operations", **event["data"]}))

    async def workflow_compile(self, event):
        """`compile_strategy` (`workflows/execution/compile.py`) progress --
        un mensaje `{status: "plan", ...}` inicial con la lista completa de
        checks (para pintar el checklist en gris de una vez), seguido de un
        `{step, status: "running"|"ok"|"error", message?}` por cada uno a
        medida que se resuelve. Ver `lifecycle.py::_deploy_or_resume` y
        `node_execution.py`'s draft `compile: true` opt-in."""
        await self.send(text_data=json.dumps({"type": "compile", **event["data"]}))
