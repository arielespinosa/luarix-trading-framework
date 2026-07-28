import pandas as pd
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.brokers.paper import PaperBroker
from app.core.models.market import Candle
from brokers.models import BrokerAccount
from core.choices import TIMEFRAME_PANDAS_FREQ
from marketdata.coverage import ensure_full_coverage, has_complete_coverage
from marketdata.serializers import CandleSerializer
from marketdata.services import ensure_coverage, get_history, get_recent_history
from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.execution.compile import compile_strategy, enumerate_candle_needs
from workflows.execution.engine import WorkflowEngine
from workflows.execution.graph_utils import reachable_from, trigger_nodes
from workflows.execution.live_manager import connected_broker_subnode, resolve_broker_account_for_on_candle
from workflows.execution.paperbroker_sim import execution_broker_for as paperbroker_execution_broker_for
from workflows.execution.paperbroker_sim import sim_time as paperbroker_sim_time
from workflows.execution.registry import get_executor
from workflows.execution.types import ExecutionState
from workflows.models import (
    NodeExecutionLog,
    NodeExecutionLogStatus,
    WorkflowGraphStatus,
    WorkflowRun,
    WorkflowRunMode,
    WorkflowRunStatus,
)
from workflows.viewsets.mixins import StrategyScopedMixin

# Ventana de historia a devolver por timeframe al inicializar el chart --
# misma "ventana amplia por defecto" que el resto del sistema usa
# (`_COMPILE_LOOKBACK_CANDLES` de abajo, `get_recent_history`'s default
# `limit`), medida en velas del PROPIO timeframe de cada necesidad (no una
# ventana de tiempo fija para todas, a diferencia de `compile_strategy`, que
# sí puede permitirse esa simplificación porque para él las velas son solo
# un prerequisito, no lo que se muestra).
_CHART_INIT_LOOKBACK_CANDLES = 500

# Ventana de lookback para compile_strategy en modo draft (opt-in, ver
# "compile" abajo) -- mismas 500 velas "recientes" que el resto del sistema
# ya usa como lookback por defecto (`get_recent_history`'s default `limit`),
# medidas en el timeframe del propio trigger. Aplica como UNA sola ventana
# de tiempo a TODAS las necesidades de velas del grafo (no una por
# timeframe) -- simplificación deliberada, ver `compile_strategy`.
_COMPILE_LOOKBACK_CANDLES = 500

# How far back to look when topping up the candle cache before a single-node
# Execute on "On Candle" -- just enough to guarantee the latest closed candle
# is present (ensure_coverage only fetches what's actually missing), not a
# full historical backfill on every click.
_EXECUTE_COVERAGE_LOOKBACK_CANDLES = 3


class WorkflowNodeExecuteView(StrategyScopedMixin, APIView):
    """"Execute" real de un nodo individual desde el builder -- corre el
    motor REAL (`WorkflowEngine`), no un mock del lado del cliente. Solo
    permitido mientras el grafo está en `draft`: reusa/crea el `active_run`
    real del grafo (mismo campo que usa un deploy real) y las escrituras de
    contexto (`Set Variable`, etc.) SÍ persisten y se acumulan entre
    corridas manuales -- ya no es un sandbox desechable. Para probar nodos
    hay que parar el despliegue primero (`stop()`); mientras esté `live`/
    `paused` este endpoint devuelve 409 y no ejecuta nada, así nunca hay
    dos cosas escribiendo en el mismo `active_run` a la vez. Ver
    `workflows/execution/lifecycle.py::_deploy_or_resume` para cómo un
    Deploy real después de haber probado nodos en draft sigue disparando
    "On Start" correctamente. Siempre ejecuta contra un `PaperBroker`,
    nunca el broker real configurado para el grafo -- un click de "Execute"
    para inspeccionar un nodo no debe poder colocar una orden real.

    Un nodo es una caja cerrada: esta vista NO premedita si una pasada va a
    necesitar datos de mercado reales. "Execute" (`mode="single"`) y
    "Execute Cascade" nunca resuelven ningún trigger ni vela por
    adelantado -- si el nodo clickeado (o cualquiera más abajo en su
    camino) resulta ser un trigger real (`on-candle`/`on-tick`), es EL
    MOTOR quien lo resuelve, perezosamente, justo cuando llega a correrlo
    (ver `_resolve_trigger_market_data` abajo y `WorkflowEngine.execute`'s
    `resolve_trigger_data`). "Execute Up To" sigue necesitando saber, de
    antemano, cuál es el trigger raíz -- eso es una pregunta estructural de
    alcanzabilidad ("root -> nodo"), no de datos de mercado; si el nodo es
    alcanzable desde más de un trigger real, se le pregunta al frontend
    cuál usar (`ambiguous_triggers`) en vez de elegir uno arbitrariamente.

    `use_real_broker` (bool, default `False`; alias antiguo
    `get_candles_from_broker`) -- cuando un On Candle
    SÍ termina resolviéndose (es el nodo clickeado o aparece más abajo en el
    camino), controla si además golpea al broker real (`ensure_coverage`,
    la llamada de red que hace lenta esta acción) o se conforma con lo que
    ya haya cacheado en la BD para ese broker/símbolo/timeframe. El
    frontend lo expone como un switch en el mismo modal de "¿compilar?".
    Y ADEMÁS decide si los nodos de cuenta/orden (Balance, Open Orders,
    Cancel All Orders, Market/Limit Order) hablan con el exchange real o
    con el PaperBroker: apagado, un borrador nunca puede mover dinero.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id, node_client_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"error": "This strategy has no saved graph yet."}, status=422)

        if graph.status != WorkflowGraphStatus.DRAFT:
            return Response(
                {"error": "Stop the deployment before testing nodes -- the strategy is currently live/paused."},
                status=409,
            )

        mode = request.data.get("mode", "cascade")
        target_node = graph.nodes.select_related("type").filter(client_id=node_client_id).first()
        if target_node is None:
            return Response({"error": "Node not found in the saved graph."}, status=404)

        edges = list(graph.edges.all())

        # `trigger_node` solo se resuelve acá por una razón ESTRUCTURAL (qué
        # nodos corren), nunca para buscar una vela de antemano -- eso lo
        # hace el motor, perezosamente (ver `_resolve_trigger_market_data`
        # más abajo).
        #
        # "up_to" SÍ necesita saber de antemano cuál es la raíz (pregunta de
        # alcanzabilidad: "root -> nodo" no se puede listar sin saber el
        # root). Los candidatos son estrictamente los triggers que
        # REALMENTE alcanzan a `target_node` (`target_node.pk` en su
        # alcance hacia adelante) -- nunca "todos los triggers del grafo".
        # "single"/"cascade": si el propio nodo clickeado es un trigger, ES
        # el trigger de esta pasada, sin ambigüedad posible (es literalmente
        # el que se clickeó); si no, no hay ningún trigger en juego.
        trigger_node = None
        if mode == "up_to":
            candidates = [t for t in trigger_nodes(graph) if target_node.pk in reachable_from(t.pk, edges)]
            if not candidates:
                return Response({"error": "This node isn't connected to any trigger yet."}, status=422)
            requested_trigger_id = request.data.get("trigger_client_id")
            if len(candidates) > 1 and not requested_trigger_id:
                return Response(
                    {
                        "error": "This node is reachable from more than one trigger — choose one.",
                        "ambiguous_triggers": [
                            {"client_id": t.client_id, "label": t.label or t.type.label} for t in candidates
                        ],
                    },
                    status=422,
                )
            trigger_node = next((t for t in candidates if t.client_id == requested_trigger_id), None) or candidates[0]
        elif target_node.type.category_id == "events":
            trigger_node = target_node

        # Reuse the graph's real, persisted `active_run` -- same field a
        # real deploy uses. Guaranteed `None` here (never set outside a real
        # deploy) unless a previous manual test already created one, in
        # which case that's exactly the accumulating context we want.
        run = graph.active_run
        if run is None:
            run = WorkflowEngine(graph).start_run(WorkflowRunMode.MANUAL)
            graph.active_run = run
            graph.save(update_fields=["active_run"])

        # `compile` is opt-in for draft (unlike Backtest/Deploy, which
        # always compile) -- a quick test click doesn't necessarily need
        # the overhead of validating every node + bulk-fetching candle
        # coverage for the whole graph every time. The frontend asks the
        # user first (AlertDialog) and only sends `compile: true` when they
        # choose "Compilar y ejecutar".
        if request.data.get("compile"):
            compile_timeframe = trigger_node.config.get("timeframe") if trigger_node else None
            now = timezone.now()
            lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[compile_timeframe or "4h"]) * _COMPILE_LOOKBACK_CANDLES
            compile_result = compile_strategy(
                graph,
                WorkflowRunMode.MANUAL,
                start=now - lookback,
                end=now,
                on_progress=lambda step, status, message=None: broadcast_workflow_run_event(
                    run.pk, "workflow_compile", {"step": step, "status": status, "message": message}
                ),
            )
            if not compile_result.ok:
                return Response({"error": "; ".join(compile_result.errors), "errors": compile_result.errors}, status=422)

        # Selección de broker: barata (sin red), así que se resuelve de una
        # sola vez para toda la pasada -- a diferencia de la vela/mercado
        # real (cara, con red), que se resuelve perezosamente más abajo.
        # Solo tiene sentido preguntarlo si HAY un trigger real en juego; si
        # no (single/cascade sobre un nodo cualquiera), un PaperBroker
        # descartable de siempre es la respuesta correcta.
        is_paperbroker = False
        if trigger_node is not None and trigger_node.type_id == "on-candle":
            subnode = connected_broker_subnode(trigger_node)
            is_paperbroker = subnode is not None and subnode.type_id == "paperbroker"

        # Opt-in explícito del usuario (switch en el mismo modal de compile,
        # default False): golpear al broker real (`ensure_coverage`, la
        # llamada de red que hace lenta a esta acción) solo si lo pide
        # explícitamente. Por defecto lee lo que ya esté cacheado en la BD
        # para ese broker/symbol/timeframe, sin red -- sigue resolviendo la
        # cuenta conectada (barato, sin red) para saber DE QUÉ broker leer,
        # simplemente no la usa para pedirle nada nuevo.
        # El interruptor "Use real broker" del modal de Execute. Gobierna DOS
        # cosas que antes estaban desacopladas y confundían:
        #   · si se le piden velas frescas al broker (`ensure_coverage`), que
        #     es lo único que hacía cuando se llamaba `get_candles_from_broker`;
        #   · y si los nodos de cuenta y de orden hablan con el exchange REAL
        #     o con el simulador (`ExecutionState.allow_real_broker`).
        # Se acepta el nombre viejo como alias para no romper un cliente que
        # todavía no se haya actualizado.
        use_real_broker = bool(
            request.data.get("use_real_broker",
                             request.data.get("get_candles_from_broker", False))
        )

        def _resolve_trigger_market_data(node):
            """Invocada por el motor, perezosamente, apenas encuentra (en
            CUALQUIER modo) un nodo trigger sin vela todavía -- contenido
            idéntico a lo que antes vivía siempre inline en este `post()`,
            corrido incondicionalmente para cualquier nodo clickeado; ahora
            solo corre si un trigger de verdad está en el camino. Lanza
            `ValueError` en vez de devolver una `Response` -- lo captura el
            `try/except` genérico del motor y queda como `NodeExecutionLog`
            FAILED solo para ESE nodo, no como un 422 que aborta todo el
            request."""
            node_timeframe = node.config.get("timeframe") or "4h"
            symbol = graph.strategy.symbol_id
            provider = None
            reference_time = timezone.now()
            if node.type_id == "on-candle":
                subnode = connected_broker_subnode(node)
                if subnode is not None and subnode.type_id == "paperbroker":
                    start_date_str = subnode.config.get("start_date")
                    if not start_date_str:
                        raise ValueError(
                            "This Paper broker sub-node needs a Start date before testing -- "
                            "set one to simulate trading forward from that date."
                        )
                    reference_time = paperbroker_sim_time(run, start_date_str, node_timeframe)
                    # provider stays None -- same "Binance by default" cached
                    # data every other unfiltered lookup already used; no
                    # `ensure_coverage` either (mirrors its own PAPER-account
                    # exception: no real broker to fetch fresh candles from).
                else:
                    account = resolve_broker_account_for_on_candle(node, graph)
                    if account is None:
                        raise ValueError(
                            "This On Candle node has no Broker sub-node connected (or its account "
                            "has no active credentials) -- attach one (Binance, Bitunix, Paper broker...) "
                            "before testing it."
                        )
                    provider = account.broker_id.lower()
                    if use_real_broker:
                        lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[node_timeframe]) * _EXECUTE_COVERAGE_LOOKBACK_CANDLES
                        ensure_coverage(account, symbol, node_timeframe, reference_time - lookback, reference_time)

            df = get_recent_history(symbol, node_timeframe, reference_time, provider=provider)
            if df.empty:
                hint = (
                    " Turn on \"Use real broker\" to fetch it."
                    if node.type_id == "on-candle" and not use_real_broker and provider is not None
                    else ""
                )
                raise ValueError(f"No recent {node_timeframe} history available for {symbol}.{hint}")

            last_row = df.iloc[-1]
            tick = Candle(
                symbol=symbol,
                timeframe=node_timeframe,
                open_time=last_row["date"] if "date" in df.columns else df.index[-1],
                open=float(last_row["open"]),
                high=float(last_row["high"]),
                low=float(last_row["low"]),
                close=float(last_row["close"]),
                volume=float(last_row.get("volume", 0) or 0),
            )
            return tick, df

        # `run` now persists across calls (it's no longer deleted at the end
        # of this request), so `NodeExecutionLog.objects.filter(run=run)`
        # would otherwise return every node log from every previous manual
        # test too -- capture what already exists first and only report
        # rows created by THIS execution.
        existing_log_ids = set(NodeExecutionLog.objects.filter(run=run).values_list("pk", flat=True))

        # No `stop_at` sent -> run the FULL reachable cascade (`stop_at_pk`
        # stays `None`, the engine doesn't truncate at all). This is
        # "Execute Cascade"'s whole point -- the previous version of this
        # line defaulted `stop_at` to `node_client_id` whenever it was
        # absent, which made `stop_at_pk` always equal the clicked node and
        # silently truncated every cascade run down to just that one node
        # (confirmed live: 3-node cascade produced only 1 log row). Only
        # truncate when a real `stop_at` is explicitly provided (the
        # separate "Execute" context-menu action, `builder.execute(id)` in
        # `flow-node.tsx`, which passes its own node id as `stop_at`).
        stop_at = request.data.get("stop_at")
        stop_at_node = None
        if stop_at:
            stop_at_node = graph.nodes.select_related("type").filter(client_id=stop_at).first()
            if stop_at_node is None:
                return Response({"error": f"stop_at node '{stop_at}' not found in the saved graph."}, status=404)

        if is_paperbroker:
            # Persistent across clicks (`paperbroker_sim.py`) -- otherwise
            # simulated fills/OCO from a previous click would vanish before
            # the "next" simulated candle sees them.
            broker = paperbroker_execution_broker_for(run, graph.strategy.capital)
        else:
            # Always a fresh, disposable PaperBroker for every other
            # trigger -- a plain "Execute" to inspect a node must never be
            # able to place a real order or accumulate simulated state
            # across clicks when the user isn't deliberately time-traveling.
            broker = PaperBroker()

        engine = WorkflowEngine(graph)
        state = engine.execute(
            run,
            trigger_node,
            None,
            None,
            broker=broker,
            stop_at_pk=stop_at_node.pk if stop_at_node else None,
            edges=edges,
            mode=mode,
            target_node_pk=target_node.pk if mode in ("single", "cascade") else None,
            resolve_trigger_data=_resolve_trigger_market_data,
            allow_real_broker=use_real_broker,
        )

        # Build response using NodeExecutionLog rows so we can include
        # the backend-generated timestamp (`tick_time`) for each node.
        # Deliberately NOT falling back to `state.executed_nodes` here
        # (removed): the engine now pre-loads cached node outputs into
        # `state.executed_nodes` for `_should_skip_node`, so iterating it
        # would include stale cached results from previous passes.
        executed: dict[str, dict] = {}
        logs = NodeExecutionLog.objects.filter(run=run).exclude(pk__in=existing_log_ids).select_related("node")
        for log in logs:
            cid = log.node.client_id
            ts = log.tick_time.isoformat() if getattr(log, "tick_time", None) else timezone.now().isoformat()
            if log.status == NodeExecutionLogStatus.SUCCESS:
                result = state.node_outputs.get(log.node.pk)
                executed[cid] = {"status": "success", "output": result.output if result else None, "time": ts}
            elif log.status == NodeExecutionLogStatus.FAILED:
                executed[cid] = {"status": "failed", "error": log.error_message, "time": ts}
            else:
                # SKIPPED and any other statuses — include error_message so
                # the frontend can show WHY it was skipped.
                executed[cid] = {"status": "skipped", "error": log.error_message, "time": ts}

        return Response({"executed": executed})


class WorkflowChartCandlesView(StrategyScopedMixin, APIView):
    """"Inicializar el chart": trae las velas de TODOS los timeframes que el
    grafo necesita (On Candle + Get Candles, cada uno con su propio broker),
    sin ejecutar ni validar nada -- a diferencia de `compile_strategy`, que
    usa la misma enumeración (`enumerate_candle_needs`) pero para GARANTIZAR
    cobertura antes de correr, esta vista es puramente informativa: el
    frontend decide qué mostrar primero (la de menor timeframe), esta vista
    solo junta los datos. Ver el plan ("Initialize chart").

    Un `need` sin broker real conectado (o con un `PaperBroker`, que no
    tiene datos propios que ofrecer) se omite en silencio -- no hay de dónde
    traer esas velas, y no es un error del usuario pedir inicializar un
    grafo que todavía no tiene todos sus brokers conectados."""

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response({"error": "This strategy has no saved graph yet."}, status=422)

        needs = enumerate_candle_needs(graph, WorkflowRunMode.MANUAL, None)
        now = timezone.now()

        series = []
        for need in needs:
            if need.broker_account is None or need.broker_account.broker_id == "PAPER":
                continue
            lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[need.timeframe]) * _CHART_INIT_LOOKBACK_CANDLES
            start = now - lookback
            if not has_complete_coverage(need.provider, need.symbol, need.timeframe, start, now):
                ensure_full_coverage(need.broker_account, need.symbol, need.timeframe, start, now)
            df = get_history(need.symbol, need.timeframe, start, now, provider=need.provider)
            if df.empty:
                continue
            # Mismos nombres de campo que el resto de la API (`time`, no
            # `date`) -- mismo patrón que `CandleViewSet.list()`'s rama
            # sintética (`marketdata/viewsets/candle.py`).
            rows = df.rename(columns={"date": "time"}).to_dict("records")
            # La vela más reciente (aún sin cerrar) puede tener `close_time`
            # NULL en DB -- al pasar por `qs.values(...)` -> DataFrame, ese
            # `None` se sube de tipo a `NaT` (columna datetime64), y
            # `CandleSerializer` (pensado para instancias reales de Candle,
            # donde `None` sigue siendo `None`) revienta con "NaTType does
            # not support utcoffset" al recibir un dict con `NaT` en vez de
            # `None`. Normalizar antes de serializar.
            for row in rows:
                if pd.isna(row.get("close_time")):
                    row["close_time"] = None
            candles = CandleSerializer(rows, many=True).data
            series.append({
                "provider": need.provider,
                "symbol": need.symbol,
                "timeframe": need.timeframe,
                "candles": candles,
            })

        return Response({"series": series})


class WorkflowNodePreviewView(StrategyScopedMixin, APIView):
    """Corre UN nodo indicador/SMC con su configuración real, usando el
    MISMO `NodeExecutor` que un run real usaría (mismo cálculo garantizado),
    pero llamándolo directo -- sin pasar por `WorkflowEngine.execute()`, que
    es donde vive TODA la escritura de `NodeExecutionLog`/`context_data`.
    Cero huella en el historial de ejecución del grafo: equivalente a
    arrastrar un indicador en `/market/chart` (`indicators/compute/views.py`),
    no a "Execute". Ver el plan ("Play" button).

    Solo nodos indicador/SMC (categorías `indicators`/`market-structure`/
    `smart-money`) -- son los únicos cuyos executors, en un run real, leen
    su `get-candles`/`on-candle` conectado vía `resolve_df`
    (`_resolve_upstream_candles`, ver `_shared.py`). ESTA vista no resuelve
    esa cadena de nodos padre a propósito (solo corre el nodo previsualizado,
    aislado, sin ejecutar ningún upstream) -- sin ninguna arista conectada
    en `state.executed_nodes`, `resolve_df` siempre cae a `state.df` acá, así
    que el preview refleja el cálculo del nodo sobre las velas que esta
    vista misma trajo (`timeframe`/`broker_account_id` del propio request),
    no necesariamente lo que vería en una corrida real con su grafo completo.

    Se crea un `WorkflowRun` real pero desechable (nunca `graph.active_run`,
    borrado al final) -- necesario porque `resolve_df()` (nodos SMC con un
    `default_timeframe` explícito) puede necesitar `state.run.graph`/
    `state.run.backtest_runs`; un `run=None` alcanzaría para el caso común
    pero rompería ese caso borde."""

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id, node_client_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        node = graph.nodes.select_related("type").filter(client_id=node_client_id).first() if graph else None
        if node is None:
            return Response({"error": "Node not found in the saved graph."}, status=404)
        if node.type.category_id not in ("indicators", "market-structure", "smart-money"):
            return Response({"error": "Only indicator/SMC nodes can be previewed."}, status=422)

        executor = get_executor(node.type_id)
        if executor is None:
            return Response({"error": f"No executor registered for '{node.type_id}'."}, status=422)

        timeframe = node.config.get("timeframe") or request.data.get("timeframe") or "4h"
        symbol = graph.strategy.symbol_id
        broker_account_id = request.data.get("broker_account_id")
        broker_account = None
        if broker_account_id:
            broker_account = BrokerAccount.objects.filter(pk=broker_account_id, owner=request.user).first()
        provider = None
        if broker_account is not None and broker_account.broker_id != "PAPER":
            provider = broker_account.broker_id.lower()
            lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[timeframe]) * _EXECUTE_COVERAGE_LOOKBACK_CANDLES
            ensure_coverage(broker_account, symbol, timeframe, timezone.now() - lookback, timezone.now())

        df = get_recent_history(symbol, timeframe, timezone.now(), provider=provider)
        if df.empty:
            return Response({"error": f"No recent {timeframe} history available for {symbol} to preview against."}, status=422)

        last_row = df.iloc[-1]
        tick = Candle(
            symbol=symbol,
            timeframe=timeframe,
            open_time=last_row["date"] if "date" in df.columns else df.index[-1],
            open=float(last_row["open"]),
            high=float(last_row["high"]),
            low=float(last_row["low"]),
            close=float(last_row["close"]),
            volume=float(last_row.get("volume", 0) or 0),
        )

        run = WorkflowRun.objects.create(
            graph=graph, run_mode=WorkflowRunMode.MANUAL, status=WorkflowRunStatus.RUNNING, started_at=timezone.now()
        )
        try:
            state = ExecutionState(tick=tick, df=df, run=run)
            result = executor.execute(node, state)
        except Exception as exc:
            return Response({"error": str(exc)}, status=422)
        finally:
            run.delete()

        return Response({"output": result.output})
