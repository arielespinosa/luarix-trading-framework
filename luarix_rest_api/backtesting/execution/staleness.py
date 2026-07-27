"""Detecta y limpia `BacktestRun`s abandonados -- si el worker de Celery se
reinicia (o crashea) a mitad de una corrida, la fila queda con
status=PENDING/RUNNING/PAUSED para siempre, sin nada que la marque FAILED
(incidente real: dos runs quedaron así cuando el worker se reinició en
medio de una corrida, bloqueando además cualquier lanzamiento nuevo para la
misma estrategia).

"Actividad real" se mide por el `NodeExecutionLog` más reciente del
`WorkflowRun` asociado (`executed_at` avanza en cada tick real), NO por
`BacktestRun.updated_at` -- ese campo solo se toca al compilar/terminar
(`PaperBacktestRunner.run()`), así que se queda fijo durante TODA la
corrida normal (`_send_progress`/`_send_trade` solo transmiten por
WebSocket, sin volver a tocar la fila), y usarlo confundiría un backtest
lento pero vivo con uno realmente muerto."""

from datetime import timedelta

from django.utils import timezone

from backtesting.execution.run_log import append_run_log
from backtesting.models import BacktestRun, BacktestRunStatus
from workflows.models import NodeExecutionLog

ACTIVE_STATUSES = (BacktestRunStatus.PENDING, BacktestRunStatus.RUNNING, BacktestRunStatus.PAUSED)
STALE_AFTER = timedelta(minutes=5)


def _last_activity_at(run: BacktestRun):
    if run.workflow_run_id is not None:
        last_log_at = (
            NodeExecutionLog.objects.filter(run_id=run.workflow_run_id)
            .order_by("-executed_at")
            .values_list("executed_at", flat=True)
            .first()
        )
        if last_log_at is not None:
            return last_log_at
    return run.updated_at


def is_stale(run: BacktestRun) -> bool:
    return timezone.now() - _last_activity_at(run) > STALE_AFTER


def reap(run: BacktestRun) -> None:
    run.status = BacktestRunStatus.FAILED
    run.save(update_fields=["status"])
    minutes = int(STALE_AFTER.total_seconds() // 60)
    append_run_log(
        run, "error",
        f"Backtest abandonado: sin actividad detectada por más de {minutes} minutos "
        "(probablemente el worker se reinició a mitad de la corrida).",
    )


def active_run_for_strategy(strategy) -> BacktestRun | None:
    """El `BacktestRun` activo más reciente de `strategy`, si hay uno de
    verdad vivo -- reapea primero cualquier candidato que resulte
    abandonado, para que un worker muerto no bloquee lanzar uno nuevo para
    siempre (ver `BacktestRunCreateSerializer.validate`)."""
    candidate = (
        BacktestRun.objects.filter(strategy=strategy, status__in=ACTIVE_STATUSES)
        .order_by("-created_at")
        .first()
    )
    if candidate is None:
        return None
    if is_stale(candidate):
        reap(candidate)
        return None
    return candidate


def reap_all_stale_runs() -> int:
    """Barrido global (ver periodic task `reap_stale_backtest_runs_task`) --
    cubre estrategias en las que nadie intentó lanzar un backtest nuevo, así
    que `active_run_for_strategy` nunca se hubiera llamado para reapearlas."""
    reaped = 0
    for run in BacktestRun.objects.filter(status__in=ACTIVE_STATUSES):
        if is_stale(run):
            reap(run)
            reaped += 1
    return reaped
