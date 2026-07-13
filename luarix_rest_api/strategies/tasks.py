from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from strategies.models import Strategy

LOG_RETENTION_DAYS = 7


@shared_task
def trim_strategy_logs() -> None:
    """Corre una vez al día (ver migración de datos que registra el
    PeriodicTask/CrontabSchedule) — a diferencia de BacktestRun.logs (que se
    arma una sola vez al final de una corrida acotada), Strategy.logs crece
    sin límite natural mientras el grafo esté desplegado, así que se recorta
    por fecha en vez de por cierre de corrida."""
    cutoff = (timezone.now() - timedelta(days=LOG_RETENTION_DAYS)).isoformat()
    for strategy in Strategy.objects.exclude(logs=[]).iterator():
        trimmed = [entry for entry in strategy.logs if entry.get("tick_time") is None or entry["tick_time"] >= cutoff]
        if len(trimmed) != len(strategy.logs):
            strategy.logs = trimmed
            strategy.save(update_fields=["logs"])
