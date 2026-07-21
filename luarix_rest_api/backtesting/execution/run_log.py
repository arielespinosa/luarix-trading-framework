from __future__ import annotations

import uuid

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.utils import timezone

from backtesting.models import BacktestRun


def append_run_log(
    run: BacktestRun,
    level: str,
    message: str,
    *,
    channel_layer=None,
    group_name: str | None = None,
) -> dict:
    """Agrega UNA entrada al log legible de la corrida (`BacktestRun.logs`,
    ya existente como campo) y la transmite en vivo por WebSocket. Mismo
    shape unificado `{id, time, level, message}` que
    `workflows/execution/log_utils.py::curate_and_append_logs` produce para
    los resúmenes de nodos -- ambas fuentes conviven en el mismo array
    cronológico y el frontend las renderiza con un solo componente.

    Re-lee `logs` directo de la DB (no confía en `run.logs` en memoria)
    antes de appendear: `PaperBacktestRunner` llama esto repetidas veces
    sobre su propia instancia de `run` de larga vida mientras la corrida
    avanza, y en paralelo `BacktestRunViewSet.pause/resume/stop` puede
    escribir sobre el MISMO campo desde un request completamente separado
    -- sin este re-fetch, una de las dos escrituras pisaría a la otra
    (read-modify-write clásico sobre un JSONField compartido).

    `channel_layer`/`group_name` -- si el caller ya los tiene calculados
    (`PaperBacktestRunner.__init__`, reusado en cada llamada dentro de la
    corrida), pasarlos evita reabrir la conexión del channel layer en el
    punto caliente. Si se omiten (un solo llamado suelto, ej. desde el
    viewset), se resuelven acá, tolerando que channels_redis no esté
    disponible -- mismo patrón que `PaperBacktestRunner.__init__`.
    """
    def _normalize_level(level: str) -> str:
        if not level:
            return "info"
        lvl = level.lower()
        if lvl in ("success", "ok", "passed"):
            return "success"
        if lvl in ("warn", "warning"):
            return "warning"
        if lvl in ("err", "error", "failed", "failure"):
            return "error"
        if lvl in ("normal", "info", "debug"):
            return "info" if lvl == "debug" else lvl
        return "info"

    entry = {
        "id": uuid.uuid4().hex,
        "time": timezone.now().isoformat(),
        "level": _normalize_level(level),
        "message": message,
    }

    current_logs = BacktestRun.objects.values_list("logs", flat=True).get(pk=run.pk)
    current_logs.append(entry)
    BacktestRun.objects.filter(pk=run.pk).update(logs=current_logs)
    run.logs = current_logs  # mantiene la instancia en memoria del caller al día

    if channel_layer is None:
        try:
            channel_layer = get_channel_layer()
        except Exception:
            channel_layer = None
    if channel_layer is None:
        return entry

    async_to_sync(channel_layer.group_send)(
        group_name or f"backtest_{run.pk}",
        {"type": "backtest_log", "data": entry},
    )
    return entry
