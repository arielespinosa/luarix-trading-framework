"""Perfil cProfile de un ciclo real "syncGraph + Execute de un nodo" --
SOLO para el equipo técnico, no se shipea ni se importa desde ningún
camino de producción.

Complementa a `query_count_report.py`: ese cuenta queries/tiempo de BD
reportado por Django (la métrica más directa para este bug, I/O-bound).
Este usa `cProfile` -- aunque el cuello de botella es I/O (espera de red
a Postgres remoto), `cProfile` igual sirve porque mide TIEMPO DE PARED
por llamada (incluye la espera), así que las funciones que más tiempo
acumulado muestren (`.create()`, `.save()`, `.all()`, `execute_sql`, el
cursor de psycopg, etc.) son exactamente las que más round-trips están
pagando -- útil para ver DÓNDE dentro de `serializer.save()`/
`engine.execute()` se concentra ese tiempo, no solo cuánto en total.

Uso (desde `luarix_rest_api/`, con el venv activo):
    python perf_analysis/profile_execute_node.py [strategy_id] [node_client_id] [top_n]

Default: strategy_id=37 ("IPDAFractals", 69 nodos reales), node_client_id=
"node_4" (On Start), top_n=25 -- mismos defaults que `query_count_report.py`.

Para inspeccionar el server YA corriendo, sin tocar código (no necesita
script propio, son wrappers externos):
    py-spy top --pid <pid>
    py-spy record -o perf_analysis/out.svg --pid <pid> --duration 30
    scalene --outfile perf_analysis/scalene_report.html manage.py runserver
"""

from __future__ import annotations

import cProfile
import os
import pstats
import sys
from pathlib import Path

import django

DJANGO_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DJANGO_PROJECT_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "luarix_rest_api.settings")
django.setup()

from django.utils import timezone  # noqa: E402

from app.core.models.market import Candle  # noqa: E402
from marketdata.services import get_recent_history  # noqa: E402
from strategies.models import Strategy  # noqa: E402
from workflows.execution.engine import WorkflowEngine  # noqa: E402
from workflows.execution.graph_utils import reachable_from, trigger_nodes  # noqa: E402
from workflows.models import WorkflowRunMode  # noqa: E402
from workflows.models.graph_serialization import edges_to_json, nodes_to_json  # noqa: E402
from workflows.serializers.graph import WorkflowGraphSyncSerializer  # noqa: E402

DEFAULT_STRATEGY_ID = 37
DEFAULT_NODE_CLIENT_ID = "node_4"
DEFAULT_TOP_N = 25


def _run_cycle(strategy_id: int, node_client_id: str) -> None:
    strategy = Strategy.objects.get(pk=strategy_id)
    graph = strategy.workflow_graph

    payload = {"name": graph.name, "version": graph.version, "nodes": nodes_to_json(graph), "edges": edges_to_json(graph)}
    serializer = WorkflowGraphSyncSerializer(data=payload)
    serializer.is_valid(raise_exception=True)
    serializer.save(strategy)

    graph.refresh_from_db()
    target_node = graph.nodes.select_related("type").filter(client_id=node_client_id).first()
    if target_node is None:
        print(f"Nodo '{node_client_id}' no encontrado en la estrategia {strategy_id}.")
        return

    edges = list(graph.edges.all())
    trigger_node = None
    for trigger in trigger_nodes(graph):
        if target_node.pk in reachable_from(trigger.pk, edges):
            trigger_node = trigger
            break
    if trigger_node is None:
        print(f"'{node_client_id}' no está conectado a ningún trigger.")
        return

    timeframe = trigger_node.config.get("timeframe") or "4h"
    symbol = graph.strategy.symbol_id

    run = graph.active_run
    if run is None:
        run = WorkflowEngine(graph).start_run(WorkflowRunMode.MANUAL)
        graph.active_run = run
        graph.save(update_fields=["active_run"])

    reference_time = timezone.now()
    df = get_recent_history(symbol, timeframe, reference_time, provider=None)
    if df.empty:
        print(f"Sin velas cacheadas de {symbol}/{timeframe} -- no se puede medir Execute.")
        return

    last_row = df.iloc[-1]
    tick = Candle(
        symbol=symbol, timeframe=timeframe,
        open_time=last_row["date"] if "date" in df.columns else df.index[-1],
        open=float(last_row["open"]), high=float(last_row["high"]),
        low=float(last_row["low"]), close=float(last_row["close"]),
        volume=float(last_row.get("volume", 0) or 0),
    )

    engine = WorkflowEngine(graph)
    engine.execute(run, trigger_node, tick, df, edges=edges)


def main() -> None:
    strategy_id = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_STRATEGY_ID
    node_client_id = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_NODE_CLIENT_ID
    top_n = int(sys.argv[3]) if len(sys.argv) > 3 else DEFAULT_TOP_N

    profiler = cProfile.Profile()
    profiler.enable()
    _run_cycle(strategy_id, node_client_id)
    profiler.disable()

    stats = pstats.Stats(profiler).sort_stats("cumulative")
    stats.print_stats(top_n)


if __name__ == "__main__":
    main()
