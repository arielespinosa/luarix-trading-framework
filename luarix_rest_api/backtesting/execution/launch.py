from backtesting.models import BacktestRun
from backtesting.tasks import run_backtest_task


def launch_backtest_run(run: BacktestRun) -> None:
    """Despacha la ejecución real de un BacktestRun ya guardado (status=
    PENDING) a Celery -- punto único de entrada para "lanzar un backtest".
    Si en el futuro hace falta lanzarlo desde otro sitio (scheduler,
    comando de management, re-run), este es el único lugar que hay que
    llamar, en vez de repetir `run_backtest_task.delay(...)` suelto."""
    run_backtest_task.delay(run.id)
