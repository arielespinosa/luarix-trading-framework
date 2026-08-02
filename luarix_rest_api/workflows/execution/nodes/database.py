"""Save Candle / Get Candles -- lectura/escritura explícita sobre la caché
compartida de velas (`marketdata.models.Candle`), para que un grafo pueda
persistir/consultar velas sin depender de que `live_manager.py` lo haga por
detrás (backtests y "Execute" de un solo nodo no pasan por ahí).

Ambos devuelven `{"status": "success"|"error", ...}` en vez de lanzar una
excepción en el camino de error -- ver `engine.py::execute()`: un executor
que lanza corta el resto del pase (salvo Continue-on-Fail) y su resultado
nunca llega a `state.node_outputs`, así que nada corriente abajo podría
leer POR QUÉ falló. El usuario pidió explícitamente poder chequear
éxito/error desde un nodo conectado -- eso solo es posible si el fallo es
un output normal, no una excepción."""

from datetime import datetime, timezone as dt_timezone

import pandas as pd

from marketdata.services import bulk_upsert_candles, get_history, get_recent_history
from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import (
    dataframe_from_candle_records,
    records,
    resolve_data_provider,
    upstream_output_by_type,
)
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _resolve_template(raw, node, state):
    """Resuelve un token `{{ $node[...] }}` si `raw` es un string que lo
    contiene -- usado por todo param `expression_toggle` de este módulo. Un
    valor NO-string (ej. `limit` como número real, escrito por el widget
    tipado en modo Fixed) pasa sin tocar. Un token que no resuelve (nodo
    desconectado) degrada a `None` en vez de devolver el texto crudo
    `{{ ... }}` (mismo criterio que `flow_control.py`/`strategy_logic.py`)."""
    if not isinstance(raw, str) or "{{" not in raw:
        return raw
    resolved = resolve_node_template(raw, node, state)
    if isinstance(resolved, str) and "{{" in resolved:
        return None
    return resolved

# Único tipo que alimenta el modo de guardado en bloque de `SaveCandleExecutor`
# -- deliberadamente NO incluye "on-candle": su unidad natural para guardar ya
# es la vela del pase (`state.tick`, el fallback de abajo), no la ventana de
# análisis (`state.df`, cientos de velas) que usan los nodos SMC/indicadores.
_BATCH_SOURCE_TYPES = ("get-candles",)


@register_executor
class SaveCandleExecutor(NodeExecutor):
    """`execute_backtest()` (ver `base.py::NodeExecutor`) es la implementación
    de referencia de "nodo con efecto externo real que se salta SOLO su
    escritura en backtest" -- en BACKTEST la vela que este nodo "guardaría"
    ya viene de la misma tabla (`compile_strategy`/`ensure_full_coverage`
    garantizan cobertura completa ANTES de que el backtest arranque -- ver
    `docs/plans/backtest_perf_plan.md`), así que reescribirla en cada vela es
    puro desperdicio de un round-trip remoto sobre un dato idéntico ya
    persistido. Confirmado con profiling: era, por sí solo, el segundo mayor
    contribuyente al tiempo de `select.select` de un backtest real. En
    vivo/paper/draft (`execute()`) el comportamiento no cambia -- ahí la vela
    sí puede ser nueva de verdad."""

    type_key = "save-candle"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return self._execute(node, state, skip_write=False)

    def execute_backtest(self, node, state: ExecutionState) -> NodeExecutionResult:
        return self._execute(node, state, skip_write=True)

    def _execute(self, node, state: ExecutionState, skip_write: bool) -> NodeExecutionResult:
        provider = resolve_data_provider(state)
        if provider is None:
            return NodeExecutionResult(output={
                "status": "error",
                "message": "No resolvable data broker account for this graph/run -- "
                            "deploy with a live data broker chosen, or backtest against a real data source account.",
            })

        # Sin parámetros propios a propósito (revisión nodo-a-nodo, grupo
        # Database Operations): un OHLCV editable a mano no tiene forma de
        # validarse (nada impediría low > high), así que la vía standalone
        # real es dejar que otro nodo TRAIGA las velas -- si un `get-candles`
        # está conectado a la entrada, se guarda TODO su lote de una vez
        # (bulk upsert), en vez de estar limitado a la única vela del tick
        # actual. Con la entrada vacía o conectada a cualquier otra cosa, el
        # comportamiento es exactamente el de siempre (una vela = el tick).
        upstream = upstream_output_by_type(node, state, _BATCH_SOURCE_TYPES)
        if upstream is not None:
            return self._save_batch(provider, upstream, skip_write=skip_write)

        tick = state.tick
        if tick is None:
            return NodeExecutionResult(output={
                "status": "error",
                "message": "No candle to save in this pass -- run this node downstream of a "
                            "trigger, or wire a Get Candles node into its input to save a batch.",
            })
        if not skip_write:
            try:
                df = pd.DataFrame([{
                    "date": tick.open_time, "open": tick.open, "high": tick.high,
                    "low": tick.low, "close": tick.close, "volume": tick.volume,
                    "close_time": tick.close_time,
                }])
                bulk_upsert_candles(provider, tick.symbol, tick.timeframe, df)
            except Exception as exc:
                return NodeExecutionResult(output={"status": "error", "message": str(exc)})
        return NodeExecutionResult(output={
            "status": "success", "symbol": tick.symbol, "timeframe": tick.timeframe,
            "time": tick.open_time.isoformat(), "provider": provider,
        })

    @staticmethod
    def _save_batch(provider: str, upstream: dict, skip_write: bool = False) -> NodeExecutionResult:
        if not isinstance(upstream, dict) or upstream.get("status") == "error":
            message = upstream.get("message", "unknown error") if isinstance(upstream, dict) else "unknown error"
            return NodeExecutionResult(output={
                "status": "error", "message": f"Upstream Get Candles failed: {message}",
            })

        candles = upstream.get("candles") or []
        symbol, timeframe = upstream.get("symbol"), upstream.get("timeframe")
        if not candles:
            return NodeExecutionResult(output={
                "status": "success", "symbol": symbol, "timeframe": timeframe,
                "count": 0, "provider": provider,
            })
        if skip_write:
            return NodeExecutionResult(output={
                "status": "success", "symbol": symbol, "timeframe": timeframe,
                "count": len(candles), "provider": provider,
            })
        try:
            df = dataframe_from_candle_records(candles)
            bulk_upsert_candles(provider, symbol, timeframe, df)
        except Exception as exc:
            return NodeExecutionResult(output={"status": "error", "message": str(exc)})
        return NodeExecutionResult(output={
            "status": "success", "symbol": symbol, "timeframe": timeframe,
            "count": len(df), "provider": provider,
        })


@register_executor
class GetCandlesExecutor(NodeExecutor):
    type_key = "get-candles"

    @staticmethod
    def _from_cache(state: ExecutionState, symbol: str, timeframe: str,
                    start, effective_end, limit: int):
        """La misma ventana que devolvería la BD, pero recortada de la
        historia YA cargada en memoria (`state.candle_cache`).

        Existe porque la historia de un backtest es ESTÁTICA: entre una vela y
        la siguiente no cambia ni una fila, solo avanza el corte. Aun así,
        cada `get-candles` disparaba su propio `get_recent_history(limit=500)`
        contra Postgres en CADA tick. En el grafo IPDAFractals eso son 2
        consultas remotas y 1.000 filas por vela, ~1.300 veces por corrida.
        Ver `docs/plans/backtest_perf_plan.md`.

        `None` si no hay precarga para este `(symbol, timeframe)` -- el
        llamador sigue por el camino de siempre. El camino en vivo y el
        "Execute" del builder nunca traen caché, así que no cambian en nada.

        ⚠ El recorte `date <= effective_end` se aplica IGUAL que en el camino
        de BD (donde lo hace `time__lte`). Es lo único que impide el
        look-ahead bias: `effective_end` es `tick.open_time`, así que la
        ventana nunca puede incluir una vela que la corrida todavía no
        alcanzó. Sin eso, precargar el rango completo haría que el backtest
        viera el futuro y sus resultados no valdrían nada."""
        cache = state.candle_cache
        if not cache:
            return None
        df = cache.get((symbol, timeframe))
        if df is None or df.empty:
            return None
        window = df[df["date"] <= effective_end]
        if start is not None:
            window = window[window["date"] >= start]
        if limit:
            window = window.tail(limit)
        # Copia: los nodos aguas abajo (pandas_ta / pandas_luarix) escriben
        # columnas sobre el DataFrame que reciben, y una vista de la caché
        # compartida se contaminaría entre velas -- y entre nodos.
        return window.reset_index(drop=True).copy()

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        tick = state.tick
        try:
            # `symbol`/`timeframe` en blanco heredan de `tick` (la vela/
            # trigger de esta pasada) cuando existe -- pero un "Execute"/
            # "Execute Cascade" clickeado directo sobre este nodo, sin
            # trigger corrido antes en la misma pasada, deja `state.tick`
            # en `None` (ver `WorkflowNodeExecuteView.post()`, mode "single"/
            # "cascade": si el nodo clickeado no es él mismo un trigger, no
            # hay ningún trigger en juego). Sin este fallback, un `tick`
            # ausente crasheaba acá con un `AttributeError` sin capturar,
            # ANTES de llegar a este mismo try -- ver la revisión nodo-a-nodo
            # del grupo Database Operations. `"4h"` no es arbitrario: es el
            # mismo default que `node_execution.py::_resolve_trigger_market_data`
            # ya usa para el mismo tipo de hueco.
            symbol = _resolve_template(node.config.get("symbol"), node, state) or (tick.symbol if tick else None)
            if not symbol:
                raise ValueError(
                    "No symbol configured and no trigger tick available in this pass -- "
                    "set Symbol explicitly, or run this node downstream of a trigger."
                )
            timeframe = node.config.get("timeframe") or (tick.timeframe if tick else None) or "4h"
            # `.get("limit") or 500` (no `.get("limit", 500)`) para que un
            # `limit` presente pero vacío (`""`, ej. un campo de número
            # vaciado en el frontend) también caiga al default, en vez de
            # que `int("")` explote.
            limit = int(_resolve_template(node.config.get("limit"), node, state) or 500)
            broker_override = node.config.get("broker")
            start_date_str = _resolve_template(node.config.get("start_date"), node, state)
            end_date_str = _resolve_template(node.config.get("end_date"), node, state)
            provider = broker_override.lower() if broker_override else resolve_data_provider(state)

            # `end_date` NUNCA puede superar la vela actual, sin importar lo
            # que el usuario configure -- un backtest no puede ver velas del
            # futuro (look-ahead bias real, no solo teórico). Sin `tick`
            # (mismo escenario standalone de arriba), "ahora" pasa a ser la
            # hora real de reloj -- sigue siendo "nunca mirar al futuro",
            # solo que no hay ninguna vela simulada de referencia.
            effective_end = tick.open_time if tick else datetime.now(dt_timezone.utc)
            if end_date_str:
                configured_end = datetime.fromisoformat(end_date_str).replace(tzinfo=dt_timezone.utc)
                effective_end = min(configured_end, effective_end)

            start = (
                datetime.fromisoformat(start_date_str).replace(tzinfo=dt_timezone.utc)
                if start_date_str else None
            )
            cached = self._from_cache(state, symbol, timeframe, start, effective_end, limit)
            if cached is not None:
                df = cached
            elif start is not None:
                df = get_history(symbol, timeframe, start, effective_end, provider=provider)
                if limit:
                    df = df.tail(limit)
            else:
                df = get_recent_history(symbol, timeframe, upto=effective_end, limit=limit, provider=provider)
        except Exception as exc:
            return NodeExecutionResult(output={"status": "error", "message": str(exc), "candles": []})
        return NodeExecutionResult(output={
            "status": "success", "symbol": symbol, "timeframe": timeframe, "candles": records(df),
        })
