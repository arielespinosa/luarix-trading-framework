from celery import shared_task

from backtesting.execution.paper_runner import PaperBacktestRunner
from backtesting.execution.staleness import reap_all_stale_runs
from backtesting.models import BacktestRun


@shared_task
def run_backtest_task(backtest_run_id: int) -> None:
    PaperBacktestRunner(BacktestRun.objects.get(pk=backtest_run_id)).run()


@shared_task
def reap_stale_backtest_runs_task() -> None:
    """Corre periódicamente (ver migración de datos que registra el
    PeriodicTask/IntervalSchedule) -- barrido de seguridad para runs
    abandonados que nadie intentó relanzar (ver `staleness.py`)."""
    reap_all_stale_runs()
