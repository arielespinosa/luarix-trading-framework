from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import datetime, timezone as dt_timezone

import pandas as pd
from app.brokers.paper import PaperBroker
from app.core.models.market import Candle as FrameworkCandle
from app.rendering.stats import BacktestStats
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.utils import timezone

from backtesting.models import (
    BacktestRun,
    BacktestRunStatus,
    Trade,
    TradeDirectionChoices,
    TradeEvent,
    TradeEventType,
    TradeExitReasonChoices,
)
from backtesting.execution.run_log import append_run_log
from backtesting.execution.speed_control import get_speed
from marketdata.coverage import candles_duration, last_closed_candle_open
from marketdata.services import get_history
from workflows.execution.compile import compile_strategy
from workflows.execution.dispatch import dispatch_on_start
from workflows.execution.engine import WorkflowEngine
from workflows.execution.execution_report_bridge import handle_execution_report
from workflows.execution.log_utils import curate_and_append_logs, shrink_output_for_log
from workflows.models import WorkflowRunMode

logger = logging.getLogger(__name__)

PAUSE_POLL_SECONDS = 0.2


def _r(value):
    """Redondea a 2 decimales cualquier métrica numérica antes de
    persistir/enviar por WebSocket -- ver docs/plans/bugs.md. `None`/bool/
    no-numéricos pasan intactos."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return round(value, 2)
    return value


class PaperBacktestRunner:
    """Conecta WorkflowEngine (detección + contexto + ejecución) con
    PaperBroker (importado tal cual, sin tocarlo) y BacktestStats (framework
    Python, ya existente) para producir un BacktestRun completo. El loop de
    velas vive acá — NO se usa PaperBroker.start_simulation() — para poder
    chequear BacktestRun.status entre velas (pausa/resume real) y emitir
    progreso por WebSocket en cada una."""

    def __init__(self, backtest_run: BacktestRun):
        self.backtest_run = backtest_run
        self.graph = backtest_run.strategy.workflow_graph
        # `get_channel_layer()` imports the configured CHANNEL_LAYERS backend
        # (channels_redis) immediately, not lazily — if that package/Redis
        # isn't available in this environment it raises instead of
        # returning None, which would otherwise take down backtest creation
        # entirely. The rest of this class already tolerates a falsy
        # `channel_layer` (see `_send_progress`/`_send_final_metrics`), and
        # the frontend doesn't consume this WS group at all today (it polls
        # the NDJSON stream endpoint instead) — so degrade to "no live WS
        # push" rather than fail the whole run.
        try:
            self.channel_layer = get_channel_layer()
        except Exception:
            self.channel_layer = None
        self.group_name = f"backtest_{backtest_run.pk}"
        self.stats = None
        self.broker: PaperBroker | None = None
        self.workflow_run = None
        # Trazabilidad Trade -> señal (ver _track_entry_nodes/_on_execution_report/
        # _persist_results) — tracking paralelo propio, BacktestStats (framework
        # raíz) no lo tiene y no se toca.
        self._entry_node_by_order_id: dict[str, object] = {}
        self._pending_trade_events: dict[str, list[dict]] = defaultdict(list)
        self._signal_snapshot_by_order_id: dict[str, dict] = {}
        # Último decil de progreso (0-10) ya logueado -- ver el log de
        # milestones dentro del loop principal, más abajo.
        self._last_progress_decile = -1
        # Comisiones REALES cobradas por el PaperBroker (0,1% por fill, ver
        # `app/brokers/paper.py::_fill`). Se acumulan de los execution reports
        # porque `BacktestStats.total_fees` NO son comisiones: es el residuo
        # `suma_de_pnl_cerrados - variacion_de_capital`, que solo coincide con
        # las comisiones cuando no queda nada abierto. Ver `_on_execution_report`.
        self._fees_paid = 0.0

    def _log(self, level: str, message: str) -> None:
        """Atajo sobre `append_run_log` que reusa el channel_layer/group_name
        ya cacheados en `__init__` -- evita resolverlos de nuevo en cada
        llamada dentro del loop de la corrida."""
        append_run_log(self.backtest_run, level, message, channel_layer=self.channel_layer, group_name=self.group_name)

    def run(self) -> None:
        run = self.backtest_run
        self._log("info", "Backtest run started")

        # Valida el grafo y garantiza cobertura de velas para TODOS los
        # `on-candle`/`get-candles` del grafo (no solo el (symbol, timeframe)
        # propio de este BacktestRun) -- reemplaza el `ensure_coverage`
        # puntual que había acá antes, que solo cubría el propio símbolo/
        # timeframe del run y dejaba cualquier otro `get-candles` de otro
        # timeframe resolviéndose perezosamente durante la corrida (con
        # riesgo real de fallar a mitad de camino por datos faltantes). Sin
        # fecha de fin real de backtest hoy -- [start_time, fin del último
        # período YA CERRADO], no `timezone.now()` literal: "ahora" casi
        # siempre cae dentro de una vela todavía en curso, así que pedirle
        # cobertura hasta ESE instante exacto exigía una vela que ningún
        # broker puede haber cerrado todavía -- la validación fallaba
        # siempre, no por datos faltantes reales (bug real reportado).
        # `last_closed_candle_open`, no `last_closed_period_end`: el tope es
        # inclusivo y se compara contra `open_time`, así que el segundo incluía
        # la vela que se está formando AHORA -- una vela que ningún broker ha
        # cerrado todavía. De ahí el "hay 1291 de 1292 esperadas" que fallaba
        # una validación por pedir el futuro, no por un dato ausente.
        run_end = last_closed_candle_open(run.timeframe, timezone.now())
        compile_result = compile_strategy(
            self.graph,
            WorkflowRunMode.BACKTEST,
            start=run.start_time,
            end=run_end,
            get_candles_broker_account=run.data_source_account,
            # El par de ESTE backtest, que no tiene por qué ser el de la
            # estrategia -- así la cobertura de velas se garantiza sobre el
            # activo que de verdad se va a operar. Ver `nodes/_shared.py::
            # run_symbol`.
            symbol=run.symbol_id,
            on_progress=lambda step, status, message=None: (
                async_to_sync(self.channel_layer.group_send)(
                    self.group_name,
                    {"type": "backtest_compile", "data": {"step": step, "status": status, "message": message}},
                )
                if self.channel_layer
                else None
            ),
        )
        if not compile_result.ok:
            run.status = BacktestRunStatus.FAILED
            run.save(update_fields=["status"])
            message = "; ".join(compile_result.errors)
            logger.warning("Backtest run %s failed to compile: %s", run.pk, message)
            # No `self._build_and_save_logs()` here -- `self.workflow_run`
            # doesn't exist yet at this point (the engine's own `WorkflowRun`
            # is only created further down, AFTER compile succeeds), so
            # there's no `NodeExecutionLog` to curate. `self._log(...)`
            # already appended a real entry to `BacktestRun.logs` directly.
            self._log("error", f"Backtest failed to compile: {message}")
            self._send_failure()
            return

        # Hasta dónde llegan REALMENTE los datos. `compile_strategy` lo recorta
        # cuando la serie termina antes del reloj -- lo normal, y por motivos
        # que no son un error (el proveedor aún no publicó la última vela, su
        # histórico acaba antes, la descarga trajo hasta donde pudo). El bucle
        # de velas termina donde hay datos, no donde dice el reloj.
        if compile_result.effective_end is not None and compile_result.effective_end < run_end:
            self._log(
                "info",
                f"Datos disponibles hasta {compile_result.effective_end.isoformat()} "
                f"(el reloj daba {run_end.isoformat()}) — el backtest termina ahí.",
            )
            run_end = compile_result.effective_end

        # PAPER no tiene una "fuente" real propia — significa "lo que ya esté
        # cacheado, venga de donde venga" (igual que compile_strategy ya lo
        # trata especial). Pasar provider="paper" filtraría por una
        # partición que nunca existe (los datos reales están bajo
        # provider="binance" etc.), rompiendo el camino de backtest más común.
        provider = None
        if run.data_source_account.broker_id != "PAPER":
            provider = run.data_source_account.broker_id.lower()

        # Warm-up de indicadores/SMC (ver el plan de perf de backtesting):
        # cada nodo indicador/SMC recalcula desde cero sobre TODA la ventana
        # que se le pasa en cada tick (no hay estado incremental, ver
        # EmaExecutor/RsiExecutor/SwingHighExecutor -- pandas_ta/
        # pandas_luarix son funciones puras de la serie completa). Eso
        # significa que alcanza con que la ventana del PRIMER tick REAL ya
        # incluya toda la historia de calentamiento -- el valor final de una
        # EMA/RSI/swing calculado una sola vez sobre 19.000 filas es
        # IDÉNTICO al que da recalcularlo vela a vela hasta llegar ahí. No
        # hace falta ejecutar el motor vela a vela sobre el rango de warm-up
        # (el loop de abajo arranca directo en `warmup_count`, no en 0);
        # solo hace falta que `history_df` arranque más atrás.
        #
        # `compile_strategy` (arriba) ya GARANTIZÓ cobertura real -- vía
        # `ensure_full_coverage`, no un "lo que haya cacheado" -- desde
        # `run.start_time` menos el warm-up de CADA need del grafo (ver
        # `enumerate_candle_needs`/`workflows/execution/warmup.py`); si no
        # pudo, `compile_result.ok` ya habría sido `False` y esta línea ni
        # se alcanza. Acá solo hace falta leer de vuelta CUÁNTO warm-up es
        # (en velas) para el need propio de este run (mismo provider/
        # symbol/timeframe) y convertirlo a un `fetch_start` real -- ya no
        # es "mejor esfuerzo", es la misma garantía que el resto de la
        # cobertura del grafo.
        own_need = next(
            (n for n in compile_result.needs if n.provider == provider and n.symbol == run.symbol_id and n.timeframe == run.timeframe),
            None,
        )
        warmup_candles = own_need.warmup_candles if own_need else 0
        fetch_start = run.start_time - candles_duration(run.timeframe, warmup_candles)

        history_df = get_history(
            run.symbol_id, run.timeframe, fetch_start, run_end,
            provider=provider,
        )

        # Historia de TODOS los `get-candles`/`on-candle` del grafo, cargada
        # de una sola vez -- ver `_preload_candle_cache`.
        candle_cache = self._preload_candle_cache(compile_result.needs, fetch_start, run_end)

        self.broker = PaperBroker(initial_balance=run.initial_capital)
        self.broker.on_kline = lambda tick: None
        self.broker.on_execution_report = self._on_execution_report

        self.stats = BacktestStats(initial_capital=run.initial_capital, symbol=run.symbol_id, start_time=run.start_time)

        engine = WorkflowEngine(self.graph)
        self.workflow_run = engine.start_run(WorkflowRunMode.BACKTEST)
        # Nodos/aristas del grafo NO cambian durante todo el backtest -- se
        # traen UNA sola vez acá y se pasan a CADA `engine.execute()` del
        # loop de abajo (`nodes=`/`edges=`), en vez de que cada tick dispare
        # su propia query idéntica. Confirmado con profiling real: sin esto,
        # ~30 queries/vela, ~7s de BD/vela -- ver el plan de perf.
        graph_nodes = list(self.graph.nodes.select_related("type").all())
        graph_edges = list(self.graph.edges.select_related("source_node__type", "target_node__type").all())
        # Igual criterio para "qué cuenta/broker le toca a cada nodo"
        # (Balance/Open Orders/Cancel Orders, ver
        # `nodes/execution.py::_account_context`) -- tampoco cambia durante
        # el backtest, y sin este caché confirmado con profiling: hasta 2
        # queries remotas por nodo, EN CADA vela.
        account_context_cache: dict[int, tuple] = {}
        trigger_nodes = [
            node for node in graph_nodes
            if node.type_id == "on-candle" and str(node.config.get("timeframe", "")).lower() == run.timeframe.lower()
        ]

        # Mismo comportamiento que un deploy en vivo (ver
        # lifecycle.py::_deploy_or_resume) -- "On Start" corre UNA vez antes
        # de que empiece el bucle de velas, para que un nodo colgado de él
        # (setup de variables, etc.) se comporte igual en backtest que en
        # vivo. `as_of=run.start_time`, no "ahora" -- On Start debe ver el
        # mundo tal como estaba al inicio del período de prueba.
        dispatch_on_start(self.graph, self.workflow_run, as_of=run.start_time, symbol=run.symbol_id)

        run.status = BacktestRunStatus.RUNNING
        run.workflow_run = self.workflow_run
        run.save(update_fields=["status", "workflow_run"])

        cancelled = False
        total_ticks = len(history_df)
        # Cuántas de esas filas son warm-up (anteriores a run.start_time,
        # ver arriba) -- el progreso 0-100% y el throttling de abajo se
        # calculan sobre `real_total_ticks` (solo el rango real), no sobre
        # `total_ticks`, para que la barra de progreso siga representando
        # exactamente lo mismo que representaba antes de agregar warm-up.
        warmup_count = int((history_df["date"] < run.start_time).sum()) if total_ticks else 0
        real_total_ticks = max(1, total_ticks - warmup_count)
        self._log(
            "info",
            f"Loaded {total_ticks} candles ({warmup_count} warm-up, {real_total_ticks} live) "
            f"from {fetch_start.isoformat()} to {run.start_time.isoformat()}",
        )
        # ~100 mensajes de progreso por corrida sin importar cuántas velas
        # tenga -- evita saturar el WebSocket en backtests largos (ver
        # docs/plans/bugs.md). Cuando el usuario pide velocidad "lenta"
        # (`get_speed` > 0, para observar el backtest correr en vivo), se
        # manda un evento por cada vela en vez de throttlear -- si no,
        # habría tramos de varios segundos de silencio en el WebSocket entre
        # mensajes throttleados, aunque el backend sí esté avanzando.
        default_progress_every = max(1, real_total_ticks // 100)
        try:
            # Arranca directo en `warmup_count`, no en 0 -- las velas de
            # warm-up no necesitan su propia iteración: la ventana del
            # primer tick REAL (`history_df.iloc[:i+1]`) ya incluye toda esa
            # historia de una sola vez (ver comentario más arriba), así que
            # iterarlas acá no aportaría nada, solo costo (chequeos de pausa/
            # cancelación por nada).
            for i in range(warmup_count, total_ticks):
                if self._wait_while_paused_then_check_cancelled():
                    cancelled = True
                    break

                row = history_df.iloc[i]
                self.broker.on_candle(symbol=run.symbol_id, interval=run.timeframe, tick=row)
                tick = FrameworkCandle.from_dataframe_row(symbol=run.symbol_id, timeframe=run.timeframe, row=row)
                window = history_df.iloc[: i + 1]

                delay = get_speed(run.pk)
                if delay:
                    time.sleep(delay)
                progress_every = 1 if delay else default_progress_every

                real_i = i - warmup_count
                for trigger in trigger_nodes:
                    state = engine.execute(
                        self.workflow_run, trigger, tick, window, broker=self.broker,
                        nodes=graph_nodes, edges=graph_edges, candle_cache=candle_cache,
                        account_context_cache=account_context_cache,
                    )
                    self._track_entry_nodes(state)
                    if real_i % progress_every == 0:
                        self._send_node_events(state, tick)

                self.stats.update_capital(self._equity(float(tick.close)), timestamp=tick.open_time)
                if real_i % progress_every == 0:
                    progress_pct = round(real_i / real_total_ticks * 100, 2)
                    self._send_progress(tick, progress_pct)
                    self._persist_progress(progress_pct)
                    decile = int(progress_pct // 10)
                    if decile > self._last_progress_decile:
                        self._last_progress_decile = decile
                        self._log("info", f"Progress {decile * 10}% — {tick.open_time.isoformat()}")

            self.stats.finish()
            engine.finish_run(self.workflow_run)
            self._persist_results(cancelled=cancelled)
            self._build_and_save_logs()
            # Se dice explícitamente cuántas posiciones quedaron ABIERTAS.
            # Sin eso, "0 trades" con el capital movido parecía dinero salido
            # de la nada: las operaciones cerradas son las únicas que cuentan
            # como trade, pero una abierta sí mueve el capital valorado a
            # mercado.
            abiertas = sum(
                1 for p in self.broker.state.positions
                if not p.closed and p.symbol.upper() == run.symbol_id.upper()
            )
            cola_abiertas = f", {abiertas} posición(es) todavía abierta(s) al cerrar el período" if abiertas else ""
            self._log(
                "success",
                f"Backtest {run.status} — {self.stats.n_trades} trades cerrados, "
                f"win rate {_r(self.stats.win_rate)}%, capital final {_r(self.stats.final_capital)} "
                f"(comisiones {_r(self._fees_paid)}){cola_abiertas}",
            )
            self._send_final_metrics(run.status)
        except Exception as exc:
            run.status = BacktestRunStatus.FAILED
            run.save(update_fields=["status"])
            logger.exception("Backtest run %s failed", run.pk)
            self._log("error", f"Backtest failed: {exc}")
            self._build_and_save_logs()
            self._send_failure()
            raise

    # --- Capital real ---------------------------------------------------------

    def _equity(self, price: float) -> float:
        """El capital de verdad: efectivo MÁS el valor de mercado de lo que
        sigue abierto.

        Antes esto era `broker.get_balance()["USDT"]` a secas, y eso no es el
        capital: es la caja. El `PaperBroker` simula al contado, así que
        VENDER acredita el importe en USDT en el acto y COMPRAR lo debita
        (`_fill`). Una posición corta todavía abierta deja por tanto la caja
        inflada con el producto de una venta que aún no se ha recomprado.

        El caso real que lo destapó: una corrida que terminó con UN corto
        abierto de 0,045 BTC @ 66.699 informaba `final_capital = 12.998` sobre
        10.000 iniciales -- +30% y un APR del 198% con **cero operaciones
        cerradas**. Esos 2.998 eran, exactamente, 0,045 × 66.699: el importe de
        la venta pendiente de recomprar. Dinero que no existía.

        Con la posición valorada a precio de mercado, esa misma corrida da
        ~9.997: los 10.000 menos la comisión de abrir. Que es lo correcto --
        abrir una posición no gana ni pierde nada todavía.

        `price` es el cierre de la vela actual. Solo se valoran las posiciones
        del par de la corrida: un grafo multi-par necesitaría el precio de cada
        uno, y valorarlas con el precio ajeno sería peor que no valorarlas.
        Hoy ningún grafo hace eso -- si algún día lo hace, esto necesita un
        precio por símbolo."""
        efectivo = self.broker.get_balance()["USDT"]
        simbolo = self.backtest_run.symbol_id.upper()
        exposicion = 0.0
        for posicion in self.broker.state.positions:
            if posicion.closed or posicion.symbol.upper() != simbolo:
                continue
            cantidad = float(posicion.quantity)
            lado = str(getattr(posicion.side, "value", posicion.side)).upper()
            # Un largo TIENE el activo (suma); un corto lo DEBE (resta). La
            # caja ya lleva la pata contraria de la entrada, así que esto la
            # compensa y deja el no realizado como única diferencia.
            exposicion += cantidad * price if lado == "BUY" else -cantidad * price
        return efectivo + exposicion

    # --- Precarga de velas ----------------------------------------------------

    def _preload_candle_cache(self, needs, fetch_start, run_end) -> dict[tuple[str, str], "pd.DataFrame"]:
        """Trae de la BD, UNA sola vez, la historia de cada `(symbol,
        timeframe)` que el grafo va a pedir durante la corrida.

        Antes, cada nodo `get-candles` disparaba su propio
        `get_recent_history(limit=500)` en CADA vela. En el grafo IPDAFractals
        (dos `get-candles`, 1d y 4h) eso eran 2 consultas remotas y 1.000
        filas transferidas por vela, unas 1.300 veces por corrida -- para leer
        siempre exactamente las mismas filas, porque la historia de un
        backtest no cambia: lo único que avanza es hasta dónde se puede mirar.
        Ese recorte lo hace ahora `GetCandlesExecutor._from_cache` con
        `date <= tick.open_time`, así que la protección contra look-ahead es
        la misma de siempre.

        `needs` es `compile_result.needs`: `compile_strategy` ya enumeró cada
        `(provider, symbol, timeframe)` del grafo y GARANTIZÓ su cobertura
        antes de llegar acá, así que esta precarga no puede encontrarse con
        huecos que no se hayan reportado ya.

        El rango es el mismo `[fetch_start, run_end]` que usa la serie
        principal -- `fetch_start` ya incluye el warm-up, así que la ventana
        del primer tick real trae toda la historia de calentamiento, igual que
        antes.

        Un `provider` en `None` (cuenta PAPER: "lo que haya cacheado, venga de
        donde venga") se resuelve acá a uno CONCRETO. No es solo por velocidad
        -- que también, porque habilita la poda de particiones -- sino por
        corrección: leer por símbolo a secas devuelve la misma vela una vez
        por cada proveedor que la tenga. Medido en esta BD: 500 filas que eran
        250 velas duplicadas. Ver `marketdata.services.resolve_cached_provider`.

        No es fatal que falle: si un `(symbol, timeframe)` no se puede
        precargar, se deja fuera de la caché y ese nodo vuelve al camino de
        BD de siempre. Lento, pero correcto."""
        from marketdata.services import resolve_cached_provider

        cache: dict[tuple[str, str], pd.DataFrame] = {}
        for need in needs:
            clave = (need.symbol, need.timeframe)
            if clave in cache:
                continue
            provider = need.provider or resolve_cached_provider(need.symbol, need.timeframe)
            try:
                df = get_history(need.symbol, need.timeframe, fetch_start, run_end, provider=provider)
            except Exception:
                logger.exception(
                    "No se pudo precargar %s %s -- ese nodo leerá de la BD vela a vela.",
                    need.symbol, need.timeframe,
                )
                continue
            if df.empty:
                continue
            cache[clave] = df
            self._log(
                "info",
                f"Preloaded {len(df)} {need.timeframe} candles of {need.symbol} "
                f"from {provider or 'any provider'} — {fetch_start.date()} to {run_end.date()}",
            )
        return cache

    # --- Pausa/resume real ---------------------------------------------------

    def _current_status(self) -> str:
        return BacktestRun.objects.values_list("status", flat=True).get(pk=self.backtest_run.pk)

    def _wait_while_paused_then_check_cancelled(self) -> bool:
        """Combina pausa + cancelación en UNA consulta por vela en el caso
        normal (no pausado) -- antes eran 2 queries independientes
        (`_wait_while_paused` + `_is_cancelled`), cada una disparando su
        propio `_current_status()`, en CADA tick, incluso cuando ninguna de
        las dos condiciones aplica (el caso normal, siempre). Solo repite la
        consulta mientras de verdad está en PAUSED (caso raro/excepcional,
        no el camino caliente). Ver el plan de perf."""
        status = self._current_status()
        while status == BacktestRunStatus.PAUSED:
            time.sleep(PAUSE_POLL_SECONDS)
            status = self._current_status()
        return status == BacktestRunStatus.CANCELLED

    # --- Trazabilidad Trade -> señal --------------------------------------------

    def _track_entry_nodes(self, state) -> None:
        """market-order/limit-order (workflows/execution/nodes/execution.py)
        ya devuelven {"exchange_order_id":..., "quantity":...} — el mismo
        exchange_order_id que después llega en el execution report
        (report["i"]) y se usa como entry_id. Genérico a propósito: no
        hardcodea qué type_id lo produjo."""
        for node_pk, result in state.node_outputs.items():
            if not isinstance(result.output, dict):
                continue
            if result.output.get("exchange_order_id"):
                order_id = str(result.output["exchange_order_id"])
                self._entry_node_by_order_id[order_id] = state.executed_nodes[node_pk]

    # --- Puente PaperBroker -> BacktestStats ----------------------------------

    def _on_execution_report(self, report: dict) -> None:
        """Traduce los execution reports de PaperBroker (formato Binance) a
        eventos de BacktestStats/TradeEvent -- backtest-only, ALREDEDOR de
        `handle_execution_report` (workflows/execution/execution_report_bridge.py),
        que hace el trabajo COMPARTIDO con el camino en vivo (dispatch.py):
        decidir OCO vs independiente, colocar TP/SL, cancelar la orden
        hermana al cerrar. Este método ya no decide nada de eso -- solo
        traduce el `ExecutionReportOutcome` que
        devuelve a lo que BacktestStats/el journal/el WS "backtest_*"
        necesitan, sin importar si la salida fue OCO o independiente."""
        exec_type = report["x"]
        order_id = str(report["i"])
        oco_list_id = str(report["g"]) if report["g"] not in (-1, None) else None
        side = report["S"]
        event_time = datetime.fromtimestamp(report["T"] / 1000, tz=dt_timezone.utc)

        if exec_type == "NEW" and oco_list_id is None:
            direction = "LONG" if side == "BUY" else "SHORT"
            self.stats.on_signal(entry_id=order_id, direction=direction, signal_time=event_time)
            self._signal_snapshot_by_order_id[order_id] = dict(self.workflow_run.context_data)
            self._pending_trade_events[order_id].append({
                "event_type": TradeEventType.SIGNAL, "timestamp": event_time,
                "payload": {"direction": direction, "order_id": order_id},
            })
            return

        # La pata perdedora del OCO (el TP o SL que NO se ejecutó) llega acá
        # como "CANCELED" -- `PaperBroker._cancel_other_leg` la emite sola en
        # cuanto la otra pata llena, sin que este runner tenga que pedirlo.
        # Sin cambios: el camino independiente no pasa por acá (sus
        # cancelaciones tampoco llevan oco_list_id, ver execution_report_bridge.py).
        if exec_type == "CANCELED" and oco_list_id is not None:
            context = self.workflow_run.context_data
            entry_id = context.get("_internal", {}).get("_oco_entry_map", {}).get(oco_list_id)
            if entry_id:
                order_type = report["o"]
                cancelled_side = "tp" if order_type == "LIMIT" else "sl"
                self._send_order_cancelled(entry_id, cancelled_side, event_time)
            return

        if exec_type != "TRADE":
            return

        # La comisión que el broker acaba de cobrar por ESTE fill. `n` viene
        # en el activo base (BTC) y `L` es el precio de ejecución, así que el
        # producto es lo que de verdad salió de la caja en USDT -- el mismo
        # `commission_quote` que `PaperBroker._fill` descuenta del balance.
        try:
            self._fees_paid += float(report.get("n") or 0) * float(report.get("L") or 0)
        except (TypeError, ValueError):
            pass

        outcome = handle_execution_report(self.workflow_run, self.broker, report)

        if outcome.kind == "entry_fill":
            self.stats.on_fill(
                entry_id=outcome.entry_id, fill_price=outcome.fill_price, tp_price=outcome.tp_price,
                sl_price=outcome.sl_price, fill_time=outcome.event_time, quantity=outcome.quantity,
                direction=outcome.direction,
            )
            self._pending_trade_events[outcome.entry_id].append({
                "event_type": TradeEventType.FILL, "timestamp": outcome.event_time,
                "payload": {
                    "fill_price": outcome.fill_price, "quantity": outcome.quantity,
                    "tp_price": outcome.tp_price, "sl_price": outcome.sl_price,
                },
            })
            if outcome.sl_price is not None and outcome.tp_price is not None:
                self._send_position_opened(
                    entry_id=outcome.entry_id, direction=outcome.direction, fill_price=outcome.fill_price,
                    tp_price=outcome.tp_price, sl_price=outcome.sl_price, fill_time=outcome.event_time,
                )
        elif outcome.kind == "exit_fill":
            if outcome.exit_reason == "TP":
                self.stats.on_tp_hit(entry_id=outcome.entry_id, exit_price=outcome.fill_price, exit_time=outcome.event_time)
                self._pending_trade_events[outcome.entry_id].append({
                    "event_type": TradeEventType.TP_HIT, "timestamp": outcome.event_time,
                    "payload": {"exit_price": outcome.fill_price},
                })
            elif outcome.exit_reason == "SL":
                self.stats.on_sl_hit(entry_id=outcome.entry_id, exit_price=outcome.fill_price, exit_time=outcome.event_time)
                self._pending_trade_events[outcome.entry_id].append({
                    "event_type": TradeEventType.SL_HIT, "timestamp": outcome.event_time,
                    "payload": {"exit_price": outcome.fill_price},
                })
            else:
                return  # entry_id no resoluble -- nada que journalizar (mismo comportamiento que antes)
            self._send_trade(outcome.entry_id)
        # kind == "ignored" -- nada que hacer, mismo comportamiento que el
        # `return` temprano que ya tenía el código original en este caso.

    # --- WebSocket -------------------------------------------------------------

    def _metrics_snapshot(self, as_of: datetime) -> dict:
        """Todas las métricas de `BacktestStats` "como si la corrida
        terminara ahora mismo" -- para el WebSocket de progreso (el usuario
        pidió ver en vivo los mismos ~24 campos que `/admin/.../BacktestRun`
        muestra al final, no solo un subconjunto). Setea `end_time`
        directo (NO llama a `stats.finish()`, que tiene efectos
        secundarios sobre `_exposure_start`/`total_exposure` que no deben
        dispararse antes de tiempo) -- `trades_per_day`/`avg_monthly_return`/
        `apr`/`backtest_duration` de `BacktestStats` (app/rendering/stats.py,
        no se toca) dependen de `end_time`, que es `None` hasta el final.
        No reusa `stats.to_dict()` porque ese redondea win_rate/
        long_win_rate/short_win_rate a 1 decimal, no 2 (inconsistente con
        `_r()`, ya usado en `_persist_results`)."""
        stats = self.stats
        stats.end_time = as_of
        return {
            "final_capital": _r(stats.capital),
            "total_pnl": _r(stats.total_pnl),
            "total_pnl_pct": _r(stats.total_pnl_pct),
            "trade_pnl": _r(stats._trade_pnl_sum),
            # Comisiones REALES acumuladas, no `stats.total_fees_abs` -- ver
            # `self._fees_paid`. Ese residuo, con una posición abierta al
            # final, informaba como "comisiones" el importe entero de la venta
            # sin recomprar (2.998 USD de "fees" sobre 10.000 de capital).
            "total_fees": _r(self._fees_paid),
            "n_trades": stats.n_trades,
            "n_tp": stats.n_tp,
            "n_sl": stats.n_sl,
            "win_rate": _r(stats.win_rate),
            "long_trades": stats.long_trades,
            "short_trades": stats.short_trades,
            "long_win_rate": _r(stats.long_win_rate),
            "short_win_rate": _r(stats.short_win_rate),
            "avg_win": _r(stats.avg_win),
            "avg_loss": _r(stats.avg_loss),
            "largest_win": _r(stats.largest_win),
            "largest_loss": _r(stats.largest_loss),
            "profit_factor": _r(stats.profit_factor) if stats.profit_factor != float("inf") else None,
            "expectancy": _r(stats.expectancy),
            "avg_trade": _r(stats.avg_trade),
            "max_consecutive_wins": stats.max_consecutive_wins,
            "max_consecutive_losses": stats.max_consecutive_losses,
            "best_run": _r(stats.best_run),
            "worst_run": _r(stats.worst_run),
            "longest_trade_duration": stats.longest_trade_duration.total_seconds(),
            "trades_per_day": _r(stats.trades_per_day),
            "avg_monthly_return": _r(stats.avg_monthly_return),
            "apr": _r(stats.apr),
            "max_drawdown": _r(stats.max_drawdown),
            "max_drawdown_pct": _r(stats.max_drawdown_pct),
        }

    def _open_positions_snapshot(self, current_price: float) -> list[dict]:
        """Posiciones YA LLENAS que siguen esperando su TP/SL -- `on_fill`
        las agrega a `stats._active`, `_close` (llamado por `on_tp_hit`/
        `on_sl_hit`) las saca, así que esto es exactamente "lo que está
        abierto ahora mismo". PnL no realizado calculado contra el precio
        actual del tick -- info que un trader real necesita ver mientras
        espera el cierre, y que hoy no se manda en ningún lado (el evento
        `"trade"` solo dispara al CERRAR)."""
        positions = []
        for entry_id, rec in self.stats._active.items():
            if rec.direction == "LONG":
                unrealized_pnl = (current_price - rec.fill_price) * rec.quantity
            else:
                unrealized_pnl = (rec.fill_price - current_price) * rec.quantity
            cost = rec.fill_price * rec.quantity
            positions.append({
                "entry_id": entry_id,
                "direction": rec.direction,
                "fill_price": _r(rec.fill_price),
                "quantity": rec.quantity,
                "tp_price": _r(rec.tp_price),
                "sl_price": _r(rec.sl_price),
                "unrealized_pnl": _r(unrealized_pnl),
                "unrealized_pnl_pct": _r(unrealized_pnl / cost * 100) if cost else 0.0,
                "fill_time": rec.fill_time.isoformat() if rec.fill_time else None,
            })
        return positions

    def _send_node_events(self, state, tick) -> None:
        """Manda un evento por WebSocket por cada nodo que se ejecutó con
        éxito en esta pasada de `engine.execute()` — sin esto, el frontend
        no tiene forma de saber "qué nodo está corriendo ahora" (el pulso
        visual del canvas, ver flow-node.tsx) porque el stream NDJSON
        (`GET .../stream/`) no fluye de verdad bajo Daphne (confirmado:
        `StreamingHttpResponse` se queda en silencio 30+s aunque el backend
        sí esté escribiendo NodeExecutionLog en tiempo real). Mismo shape que
        el evento "node" del NDJSON (ver `run.py::_event_stream`) para que el
        frontend reutilice el mismo `applyNodeEvent`/`describeEvent`."""
        if not self.channel_layer:
            return
        for node in state.executed_nodes.values():
            result = state.node_outputs.get(node.pk)
            raw_output = result.output if result else None
            output = raw_output if isinstance(raw_output, (dict, list, str, int, float, bool, type(None))) else str(raw_output)
            # Recortado ANTES de salir por el WebSocket. Un `get-candles`
            # devuelve 500 velas (~50 KB); mandarlas por cada nodo y cada tick
            # muestreado llenaba de megabytes el store del navegador
            # (`useRunStore.nodeEvents` acumula sin tope), y con el backtest ya
            # rápido eso terminaba en la pestaña muriéndose. El pulso del
            # canvas solo necesita saber QUÉ nodo corrió y un resumen de lo que
            # produjo. Ver `docs/plans/backtest_perf_plan.md`.
            output = shrink_output_for_log(output)
            async_to_sync(self.channel_layer.group_send)(self.group_name, {
                "type": "backtest_node",
                "data": {
                    "node_client_id": node.client_id,
                    "node_type_id": node.type_id,
                    "status": "success",
                    "output": output,
                    "tick_time": tick.open_time.isoformat(),
                    "time": tick.open_time.isoformat(),
                },
            })

    # Cada cuánto, como MÍNIMO, se escribe el progreso en la BD. El bucle
    # llama a `_persist_progress` ~100 veces por corrida (una por cada 1% de
    # avance), y sobre una base remota eso serían ~100 escrituras seguidas
    # compitiendo con el propio backtest. 2 segundos da una barra que se mueve
    # de forma fluida a ojo humano sin castigar la corrida.
    PROGRESS_PERSIST_SECONDS = 2.0

    def _persist_progress(self, progress_pct: float) -> None:
        """Guarda el avance y las métricas de cabecera MIENTRAS la corrida va.

        Antes, `BacktestRun` no recibía ni una escritura entre "RUNNING" y el
        bloque final: todas las métricas se calculaban en `stats.finish()` y se
        persistían de golpe al terminar (está documentado en el docstring del
        modelo: "son null/blank hasta status=COMPLETED"). Consecuencia real
        reportada: la tabla History mostraba una corrida "Running" con
        +0% / 0.0% / 0 trades durante minutos, aunque el worker ya llevara
        decenas de operaciones cerradas -- indistinguible de una corrida
        colgada. Y si el usuario salía de la vista Live, no había forma de
        volver a saber cómo iba: el progreso solo existía en el WebSocket.

        Se guardan las tres métricas de la tabla (`n_trades`, `total_pnl_pct`,
        `win_rate`) más `progress_pct`, no las 30 -- son las que se enseñan, y
        las demás dependen de `stats.finish()` para tener sentido.

        `update_fields` explícito: escribir el `run` completo pisaría el
        `equity_curve`/`logs` que otros caminos actualizan, y son las columnas
        más grandes de la fila.

        No propaga: un fallo al guardar el progreso no puede tumbar un backtest
        que por lo demás va bien."""
        ahora = time.monotonic()
        ultimo = getattr(self, "_last_progress_persist", None)
        if ultimo is not None and ahora - ultimo < self.PROGRESS_PERSIST_SECONDS:
            return
        self._last_progress_persist = ahora

        stats = self.stats
        try:
            BacktestRun.objects.filter(pk=self.backtest_run.pk).update(
                progress_pct=progress_pct,
                n_trades=stats.n_trades,
                total_pnl_pct=_r(stats.total_pnl_pct),
                win_rate=_r(stats.win_rate),
            )
        except Exception:
            logger.exception("No se pudo persistir el progreso del backtest %s", self.backtest_run.pk)

    def _send_progress(self, tick, progress_pct: float) -> None:
        if not self.channel_layer:
            return
        data = {
            "time": tick.open_time.isoformat(),
            "close": tick.close,
            "progress_pct": progress_pct,
            **self._metrics_snapshot(tick.open_time),
            "open_positions": self._open_positions_snapshot(tick.close),
        }
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_progress",
            "data": data,
        })

    def _send_trade(self, entry_id: str) -> None:
        """Manda una entrada CERRADA (TP o SL) por WebSocket apenas ocurre,
        para una tabla de entradas en vivo en el cliente -- sin persistir
        nada antes de tiempo (el `Trade` real recién se crea en
        `_persist_results`, al final, como ya estaba decidido)."""
        rec = self.stats.trades.get(entry_id)
        if rec is None:
            return
        self._log(
            "success" if rec.exit_reason == "TP" else "warning",
            f"Trade closed via {rec.exit_reason} — PnL {_r(rec.pnl)} ({_r(rec.pnl_pct)}%)",
        )
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_trade",
            "data": {
                "entry_id": entry_id,
                "direction": rec.direction,
                "fill_price": _r(rec.fill_price),
                "tp_price": _r(rec.tp_price),
                "sl_price": _r(rec.sl_price),
                "quantity": rec.quantity,
                "exit_price": _r(rec.exit_price),
                "exit_reason": rec.exit_reason,
                "pnl": _r(rec.pnl),
                "pnl_pct": _r(rec.pnl_pct),
                "fill_time": rec.fill_time.isoformat() if rec.fill_time else None,
                "exit_time": rec.exit_time.isoformat() if rec.exit_time else None,
            },
        })

    def _send_position_opened(
        self, entry_id: str, direction: str, fill_price: float,
        tp_price: float | None, sl_price: float | None, fill_time,
    ) -> None:
        """Manda esto justo cuando se coloca el OCO (TP+SL) real de una
        entrada recién llenada -- a diferencia de `_send_trade` (que solo
        dispara cuando la posición YA CERRÓ), esto da al frontend el precio
        de entrada real desde el momento en que la posición ABRE, para poder
        dibujar la zona de TP/SL (no solo una línea plana) mientras sigue
        abierta."""
        self._log(
            "success",
            f"Position opened {direction} @ {_r(fill_price)} (TP {_r(tp_price)} / SL {_r(sl_price)})",
        )
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_position_opened",
            "data": {
                "entry_id": entry_id,
                "direction": direction,
                "fill_price": _r(fill_price),
                "tp_price": _r(tp_price) if tp_price is not None else None,
                "sl_price": _r(sl_price) if sl_price is not None else None,
                "fill_time": fill_time.isoformat(),
            },
        })

    def _send_order_cancelled(self, entry_id: str, side: str, cancelled_time) -> None:
        """La pata perdedora de un OCO (el TP o SL que no se ejecutó porque
        la otra ya cerró la posición) -- puramente informativo para el
        frontend, no persiste nada (la fila `Trade` real ya se resolvió por
        el lado que sí llenó, ver `_send_trade`)."""
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_order_cancelled",
            "data": {
                "entry_id": entry_id,
                "side": side,
                "cancelled_time": cancelled_time.isoformat(),
            },
        })

    def _send_final_metrics(self, status: str) -> None:
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_complete",
            "data": {"status": status, **self.stats.to_dict()},
        })

    def _send_failure(self) -> None:
        """Igual que `_send_final_metrics` pero sin depender de `self.stats`
        (puede estar en un estado incompleto si la excepción ocurrió a
        mitad de la corrida, antes de `stats.finish()`) -- el frontend solo
        necesita el `status` para salir de "running" (`applyComplete`, ver
        `lib/run-store.ts`), sin importar el resto de las métricas."""
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_complete",
            "data": {"status": BacktestRunStatus.FAILED},
        })

    # --- Log persistente y legible --------------------------------------------

    def _build_and_save_logs(self) -> None:
        """Se llama una sola vez, al final de la corrida (haya terminado
        bien, cancelada, o con una excepción — por eso se invoca desde ambos
        caminos de run()), porque un backtest tiene un final natural bien
        definido — a diferencia de una estrategia en vivo (ver
        workflows/execution/dispatch.py, que llama esto mismo por cada
        pasada en vez de al final)."""
        curate_and_append_logs(self.workflow_run, self.backtest_run, "logs")

    # --- Persistencia ----------------------------------------------------------

    def _persist_results(self, cancelled: bool = False) -> None:
        run = self.backtest_run
        stats = self.stats

        run.final_capital = _r(stats.final_capital)
        run.end_time = stats.end_time
        run.processing_time_seconds = _r(stats.processing_time_seconds)
        run.equity_curve = [[ts.isoformat(), _r(cap)] for ts, cap in stats.equity_curve]
        run.total_pnl = _r(stats.total_pnl)
        run.total_pnl_pct = _r(stats.total_pnl_pct)
        run.trade_pnl = _r(stats._trade_pnl_sum)
        run.total_fees = _r(self._fees_paid)
        run.n_trades = stats.n_trades
        run.n_tp = stats.n_tp
        run.n_sl = stats.n_sl
        run.win_rate = _r(stats.win_rate)
        run.long_trades = stats.long_trades
        run.short_trades = stats.short_trades
        run.long_win_rate = _r(stats.long_win_rate)
        run.short_win_rate = _r(stats.short_win_rate)
        run.avg_win = _r(stats.avg_win)
        run.avg_loss = _r(stats.avg_loss)
        run.largest_win = _r(stats.largest_win)
        run.largest_loss = _r(stats.largest_loss)
        run.profit_factor = _r(stats.profit_factor) if stats.profit_factor != float("inf") else None
        run.expectancy = _r(stats.expectancy)
        run.avg_trade = _r(stats.avg_trade)
        run.max_consecutive_wins = stats.max_consecutive_wins
        run.max_consecutive_losses = stats.max_consecutive_losses
        run.best_run = _r(stats.best_run)
        run.worst_run = _r(stats.worst_run)
        run.longest_trade_duration = stats.longest_trade_duration
        run.trades_per_day = _r(stats.trades_per_day)
        run.avg_monthly_return = _r(stats.avg_monthly_return)
        run.apr = _r(stats.apr)
        run.max_drawdown = _r(stats.max_drawdown)
        run.max_drawdown_pct = _r(stats.max_drawdown_pct)
        run.status = BacktestRunStatus.CANCELLED if cancelled else BacktestRunStatus.COMPLETED
        run.save()

        for entry_id, rec in stats.trades.items():
            trade, _ = Trade.objects.update_or_create(
                backtest_run=run, entry_id=entry_id,
                defaults=dict(
                    direction=TradeDirectionChoices.LONG if rec.direction == "LONG" else TradeDirectionChoices.SHORT,
                    signal_time=rec.signal_time,
                    fill_time=rec.fill_time,
                    fill_price=_r(rec.fill_price),
                    tp_price=_r(rec.tp_price),
                    sl_price=_r(rec.sl_price),
                    # quantity NO se redondea a 2 decimales -- una cantidad
                    # de BTC como 0.0367 perdería ~9% de precisión real
                    # (0.04), a diferencia de precios/PnL en USD donde 2
                    # decimales es la precisión natural.
                    quantity=rec.quantity,
                    exit_time=rec.exit_time,
                    exit_price=_r(rec.exit_price),
                    exit_reason=(
                        TradeExitReasonChoices.TP if rec.exit_reason == "TP"
                        else TradeExitReasonChoices.SL if rec.exit_reason == "SL" else None
                    ),
                    pnl=_r(rec.pnl),
                    pnl_pct=_r(rec.pnl_pct),
                    hold_duration=rec.hold_duration,
                    entry_node=self._entry_node_by_order_id.get(entry_id),
                    signal_snapshot=self._signal_snapshot_by_order_id.get(entry_id, {}),
                ),
            )
            TradeEvent.objects.bulk_create([
                TradeEvent(trade=trade, **event) for event in self._pending_trade_events.get(entry_id, [])
            ])
