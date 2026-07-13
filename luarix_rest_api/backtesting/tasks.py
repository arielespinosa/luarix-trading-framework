from celery import shared_task

from backtesting.execution.paper_runner import PaperBacktestRunner
from backtesting.models import BacktestRun


@shared_task
def run_backtest_task(backtest_run_id: int) -> None:
    PaperBacktestRunner(BacktestRun.objects.get(pk=backtest_run_id)).run()
