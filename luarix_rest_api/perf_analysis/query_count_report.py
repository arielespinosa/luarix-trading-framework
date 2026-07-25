"""Reporte de cantidad de queries + tiempo de BD para un ciclo real
"syncGraph + Execute de un nodo" -- SOLO para el equipo técnico, no se
shipea ni se importa desde ningún camino de producción.

Por qué esto y no solo `cProfile`: el cuello de botella acá es I/O (ida y
vuelta a una Postgres remota), no CPU -- lo que más importa medir es
CANTIDAD de queries y tiempo de BD reportado por Django, no dónde se
gastan ciclos de CPU. `CaptureQueriesContext` da exactamente eso, sin
instrumentar nada.

Uso (desde `luarix_rest_api/`, con el venv activo):
    python perf_analysis/query_count_report.py [strategy_id] [node_client_id]

Default: strategy_id=37 ("IPDAFractals", 69 nodos reales), node_client_id=
"node_4" (On Start -- el único trigger de esta estrategia sin dependencia
de broker, mismo criterio ya usado por los Playwright specs de esta
sesión).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import django

DJANGO_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DJANGO_PROJECT_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "luarix_rest_api.settings")
django.setup()

import datetime as dt  # noqa: E402

from django.db import connections  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402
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


def _report(label: str, ctx: CaptureQueriesContext) -> None:
    total_time = sum(float(q["time"]) for q in ctx.captured_queries)
    print(f"  {label}: {len(ctx.captured_queries)} queries, {total_time:.3f}s de BD reportado por Django")


def main() -> None:
    strategy_id = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_STRATEGY_ID
    node_client_id = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_NODE_CLIENT_ID

    strategy = Strategy.objects.get(pk=strategy_id)
    graph = strategy.workflow_graph
    print(f"Estrategia {strategy_id} ({strategy.name}) -- {graph.nodes.count()} nodos, {graph.edges.count()} aristas\n")

    # --- Paso 1: syncGraph -- se re-manda el grafo TAL COMO ESTÁ en la BD
    # (equivalente a que el usuario no haya tocado nada desde el último
    # save real -- el peor/mejor caso según qué se esté midiendo: query
    # count de un sync que en la práctica es un no-op de contenido).
    #
    # `is_valid()` va DENTRO del bloque medido -- quedaba afuera antes, y
    # eso escondió un N+1 real (PrimaryKeyRelatedField de GraphNodeSerializer
    # hacía un .get(pk=...) POR NODO durante la validación, encontrado recién
    # con `profile_execute_node.py`/cProfile: 69 queries/8.5s para esta
    # misma estrategia, más caro que el resto del ciclo entero). El propio
    # request real (`WorkflowGraphView.put`) llama is_valid() antes de
    # save() en el mismo request, así que separar la medición acá escondía
    # justamente el costo que este script existe para encontrar.
    payload = {"name": graph.name, "version": graph.version, "nodes": nodes_to_json(graph), "edges": edges_to_json(graph)}
    serializer = WorkflowGraphSyncSerializer(data=payload)

    with CaptureQueriesContext(connections["default"]) as sync_ctx:
        serializer.is_valid(raise_exception=True)
        serializer.save(strategy)
    _report("syncGraph", sync_ctx)

    # --- Paso 2: Execute de UN nodo -- mismo camino que
    # WorkflowNodeExecuteView.post() para un trigger no-"on-candle" (ver
    # node_execution.py) -- evita la rama de resolución de broker/candle en
    # vivo, que no aplica al nodo default de este script.
    graph.refresh_from_db()
    target_node = graph.nodes.select_related("type").filter(client_id=node_client_id).first()
    if target_node is None:
        print(f"Nodo '{node_client_id}' no encontrado en la estrategia {strategy_id}.")
        return

    with CaptureQueriesContext(connections["default"]) as execute_ctx:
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
        engine.execute(run, trigger_node, tick, df)
    _report("Execute", execute_ctx)

    total_queries = len(sync_ctx.captured_queries) + len(execute_ctx.captured_queries)
    total_time = sum(float(q["time"]) for q in sync_ctx.captured_queries) + sum(
        float(q["time"]) for q in execute_ctx.captured_queries
    )
    print(f"\nTotal: {total_queries} queries, {total_time:.3f}s de BD reportado por Django")
    print("(no incluye latencia de red HTTP navegador<->server, ni el round-trip TLS de conexión si aplica.)")


if __name__ == "__main__":
    main()
