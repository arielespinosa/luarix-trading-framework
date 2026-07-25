import json

from channels.generic.websocket import AsyncWebsocketConsumer


class BacktestConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.run_id = self.scope["url_route"]["kwargs"]["run_id"]
        self.group_name = f"backtest_{self.run_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def backtest_progress(self, event):
        await self.send(text_data=json.dumps({"type": "progress", **event["data"]}))

    async def backtest_trade(self, event):
        await self.send(text_data=json.dumps({"type": "trade", **event["data"]}))

    async def backtest_node(self, event):
        await self.send(text_data=json.dumps({"type": "node", **event["data"]}))

    async def backtest_complete(self, event):
        await self.send(text_data=json.dumps({"type": "complete", **event["data"]}))

    async def backtest_position_opened(self, event):
        await self.send(text_data=json.dumps({"type": "position_opened", **event["data"]}))

    async def backtest_order_cancelled(self, event):
        await self.send(text_data=json.dumps({"type": "order_cancelled", **event["data"]}))

    async def backtest_log(self, event):
        await self.send(text_data=json.dumps({"type": "log", **event["data"]}))

    async def backtest_compile(self, event):
        """`compile_strategy` (`workflows/execution/compile.py`) progress --
        mismo shape que `workflows/consumer.py::WorkflowRunConsumer.
        workflow_compile`, ver `PaperBacktestRunner.run()`."""
        await self.send(text_data=json.dumps({"type": "compile", **event["data"]}))
