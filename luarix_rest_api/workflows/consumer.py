import json

from channels.generic.websocket import AsyncWebsocketConsumer


class WorkflowRunConsumer(AsyncWebsocketConsumer):
    """Streaming en vivo de un `WorkflowRun` desplegado — mismo patrón que
    `backtesting/consumer.py::BacktestConsumer`, un grupo por run
    (`workflow_run_{run_id}`) y un handler por tipo de evento. Los eventos
    los emite `workflows/execution/broadcast.py::broadcast_workflow_run_event`,
    llamado desde `dispatch.py` (nodos ejecutados) y `log_utils.py` (logs)."""

    async def connect(self):
        self.run_id = self.scope["url_route"]["kwargs"]["run_id"]
        self.group_name = f"workflow_run_{self.run_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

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
