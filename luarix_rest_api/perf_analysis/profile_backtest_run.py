"""Perfil de un backtest REAL (`PaperBacktestRunner.run()` completo, no un
solo `engine.execute()`) -- SOLO para el equipo técnico, no se shipea ni se
importa desde ningún camino de producción.

Complementa a `query_count_report.py`/`profile_execute_node.py`: esos dos
miden UN ciclo (`syncGraph` + un `execute()`), lo que no puede mostrar el
efecto acumulado de correr `execute()` cientos/miles de veces seguidas en
el mismo proceso -- exactamente el escenario real reportado como lento
("15% en 45 minutos"). Este script corre el LOOP real de un backtest corto
(unos días/semanas de velas, no meses -- suficiente para medir queries/tick
de forma representativa sin tardar 45 minutos en sí mismo) y reporta:

- Cantidad total de queries + tiempo de BD reportado por Django
  (`CaptureQueriesContext`, mismo criterio que `query_count_report.py`: acá
  el cuello de botella es I/O contra Postgres remoto, no CPU).
- Queries/tick y tiempo de BD/tick promedio -- la métrica comparable
  directamente contra el reporte real de Ossuan (segundos por vela).
- Opcional (`--cprofile`): además, un perfil `cProfile` del mismo tramo,
  para ver EN QUÉ función se concentra el tiempo (mismo criterio que
  `profile_execute_node.py`).

Crea un `BacktestRun` real (necesario -- `PaperBacktestRunner` opera sobre
un `BacktestRun`/`WorkflowRun` persistidos de principio a fin, no hay forma
de correr `run()` sin ellos) y lo borra al final, en un `finally` -- no dejar
basura de corridas de diagnóstico en la base real.

Uso (desde `luarix_rest_api/`, con el venv activo):
    python perf_analysis/profile_backtest_run.py [strategy_id] [days] [--cprofile]

Default: strategy_id=37 ("IPDAFractals"), days=60 -- ~360 velas de 4h,
suficiente para un promedio estable sin tardar demasiado en correr el
script en sí. La ventana se ancla a una fecha FIJA dentro de datos ya
cacheados (no "ahora") congelando `timezone.now()` -- así el script nunca
dispara una llamada real al broker por cobertura faltante, sin importar
cuándo se corra.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest.mock import patch

import django

DJANGO_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DJANGO_PROJECT_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "luarix_rest_api.settings")
django.setup()

from django.db import connections  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from backtesting.execution.paper_runner import PaperBacktestRunner  # noqa: E402
from backtesting.models import BacktestRun, BacktestRunStatus  # noqa: E402
from brokers.models import BrokerAccount  # noqa: E402
from core.choices import TimeframeChoices  # noqa: E402
from marketdata.models import Candle  # noqa: E402
from strategies.models import Strategy  # noqa: E402

DEFAULT_STRATEGY_ID = 37
DEFAULT_DAYS = 60
# Fecha fija dentro de la ventana con datos ya cacheados (ver docstring) --
# ni el `start_time` del run ni "ahora" se acercan al borde real de lo
# cacheado, para que `compile_strategy` encuentre cobertura completa sin
# tocar ningún broker.
FROZEN_NOW = datetime(2026, 7, 1, tzinfo=dt_timezone.utc)


def _timeframe_to_hours(timeframe: str) -> float:
    unit = timeframe[-1].lower()
    value = float(timeframe[:-1])
    return {"m": value / 60, "h": value, "d": value * 24, "w": value * 24 * 7}.get(unit, value)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    use_cprofile = "--cprofile" in sys.argv
    strategy_id = int(args[0]) if len(args) > 0 else DEFAULT_STRATEGY_ID
    days = int(args[1]) if len(args) > 1 else DEFAULT_DAYS

    strategy = Strategy.objects.get(pk=strategy_id)
    graph = strategy.workflow_graph
    trigger = graph.nodes.filter(type_id="on-candle").first()
    if trigger is None:
        print(f"Estrategia {strategy_id} no tiene ningún nodo on-candle.")
        return
    timeframe = trigger.config.get("timeframe", "4h")

    start_time = FROZEN_NOW - timedelta(days=days)

    expected_ticks = max(1, int(days * 24 / _timeframe_to_hours(timeframe)))
    cached = Candle.objects.filter(
        symbol=strategy.symbol_id, interval_code=timeframe, time__gte=start_time, time__lte=FROZEN_NOW,
    ).count()
    print(
        f"Estrategia {strategy_id} ({strategy.name}) -- {graph.nodes.count()} nodos, "
        f"symbol={strategy.symbol_id}, timeframe={timeframe}\n"
        f"Ventana: {start_time.isoformat()} -> {FROZEN_NOW.isoformat()} "
        f"(~{expected_ticks} velas esperadas, {cached} cacheadas)\n"
    )
    if cached < expected_ticks * 0.9:
        print(
            "AVISO: la ventana elegida no parece tener cobertura completa cacheada -- "
            "compile_strategy podría intentar llamar a un broker real. Elegí otro `days`/estrategia, "
            "o backfillea antes de correr este script."
        )

    account = (
        BrokerAccount.objects.filter(owner=strategy.owner, broker__code="BINANCE").first()
        or BrokerAccount.objects.filter(broker__code="BINANCE").first()
    )
    if account is None:
        print("No hay ninguna BrokerAccount de Binance disponible para usar como data_source_account.")
        return

    run = BacktestRun.objects.create(
        owner=strategy.owner, strategy=strategy, data_source_account=account, symbol=strategy.symbol,
        timeframe=timeframe, initial_capital=1000.0, start_time=start_time, status=BacktestRunStatus.PENDING,
    )
    print(f"BacktestRun de diagnóstico creado: pk={run.pk} (se borra al final)\n")

    try:
        with patch("django.utils.timezone.now", return_value=FROZEN_NOW):
            runner = PaperBacktestRunner(run)
            # Sin WebSocket para este diagnóstico -- la clase ya tolera
            # `channel_layer=None` por diseño (degrada a "sin push en vivo",
            # ver su propio __init__). Aislar esto del round-trip real a
            # Redis/channels_redis evita que un problema AJENO (channel
            # layer/asgiref en este entorno) contamine la medición de DB
            # que este script existe para hacer.
            runner.channel_layer = None
            if use_cprofile:
                import cProfile
                import pstats

                profiler = cProfile.Profile()
                profiler.enable()
                runner.run()
                profiler.disable()
                stats = pstats.Stats(profiler).sort_stats("cumulative")
                stats.print_stats(30)
                print()
            else:
                with CaptureQueriesContext(connections["default"]) as ctx:
                    runner.run()
                total_queries = len(ctx.captured_queries)
                total_time = sum(float(q["time"]) for q in ctx.captured_queries)
                run.refresh_from_db()
                # `real_total_ticks` no queda expuesto directo -- se re-deriva
                # igual que `paper_runner.py` (velas desde `start_time`, no
                # las de warm-up).
                real_ticks = Candle.objects.filter(
                    symbol=strategy.symbol_id, interval_code=timeframe,
                    time__gte=start_time, time__lte=FROZEN_NOW,
                ).count()
                real_ticks = max(1, real_ticks)
                print(f"Total: {total_queries} queries, {total_time:.3f}s de BD reportado por Django")
                print(f"Velas reales procesadas (aprox.): {real_ticks}")
                print(f"Promedio: {total_queries / real_ticks:.2f} queries/vela, {total_time / real_ticks * 1000:.1f}ms de BD/vela")
                print(f"Status final del run: {run.status}")
    finally:
        # Limpieza -- este run es puramente de diagnóstico, no debe quedar
        # en la base real. `workflow_run`/NodeExecutionLog/Trade cuelgan de
        # `on_delete` en cascada o SET_NULL según el modelo; no hace falta
        # borrarlos a mano acá.
        run.delete()
        print(f"\nBacktestRun de diagnóstico pk={run.pk} borrado.")


if __name__ == "__main__":
    main()
