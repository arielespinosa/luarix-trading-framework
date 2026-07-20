from __future__ import annotations

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def broadcast_workflow_run_event(run_id: int, event_type: str, data: dict) -> None:
    """Empuja un evento en vivo al grupo `workflow_run_{run_id}`
    (`workflows/consumer.py::WorkflowRunConsumer`) — mismo patrón que
    `backtesting/execution/run_log.py::append_run_log` usa para backtests,
    tolerando que `channels_redis` no esté disponible (ej. dev sin Redis)."""
    try:
        channel_layer = get_channel_layer()
    except Exception:
        channel_layer = None
    if channel_layer is None:
        return
    async_to_sync(channel_layer.group_send)(
        f"workflow_run_{run_id}",
        {"type": event_type, "data": data},
    )
