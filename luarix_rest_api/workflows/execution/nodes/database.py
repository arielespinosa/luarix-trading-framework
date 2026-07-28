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

from marketdata.partition_utils import ensure_partition_exists
from marketdata.services import bulk_upsert_candles, get_history, get_recent_history
from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import records, resolve_data_provider
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class SaveCandleExecutor(NodeExecutor):
    type_key = "save-candle"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        tick = state.tick
        provider = resolve_data_provider(state)
        if provider is None:
            return NodeExecutionResult(output={
                "status": "error",
                "message": "No resolvable data broker account for this graph/run -- "
                            "deploy with a live data broker chosen, or backtest against a real data source account.",
            })
        try:
            df = pd.DataFrame([{
                "date": tick.open_time, "open": tick.open, "high": tick.high,
                "low": tick.low, "close": tick.close, "volume": tick.volume,
                "close_time": tick.close_time,
            }])
            ensure_partition_exists(provider, tick.symbol)
            bulk_upsert_candles(provider, tick.symbol, tick.timeframe, df)
        except Exception as exc:
            return NodeExecutionResult(output={"status": "error", "message": str(exc)})
        return NodeExecutionResult(output={
            "status": "success", "symbol": tick.symbol, "timeframe": tick.timeframe,
            "time": tick.open_time.isoformat(), "provider": provider,
        })


@register_executor
class GetCandlesExecutor(NodeExecutor):
    type_key = "get-candles"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        tick = state.tick
        timeframe = node.config.get("timeframe") or tick.timeframe
        limit = int(node.config.get("limit", 500))
        broker_override = node.config.get("broker")
        start_date_str = node.config.get("start_date")
        end_date_str = node.config.get("end_date")
        try:
            provider = broker_override.lower() if broker_override else resolve_data_provider(state)

            # `end_date` NUNCA puede superar la vela actual, sin importar lo
            # que el usuario configure -- un backtest no puede ver velas del
            # futuro (look-ahead bias real, no solo teórico).
            effective_end = tick.open_time
            if end_date_str:
                configured_end = datetime.fromisoformat(end_date_str).replace(tzinfo=dt_timezone.utc)
                effective_end = min(configured_end, tick.open_time)

            if start_date_str:
                start = datetime.fromisoformat(start_date_str).replace(tzinfo=dt_timezone.utc)
                df = get_history(tick.symbol, timeframe, start, effective_end, provider=provider)
                if limit:
                    df = df.tail(limit)
            else:
                df = get_recent_history(tick.symbol, timeframe, upto=effective_end, limit=limit, provider=provider)
        except Exception as exc:
            return NodeExecutionResult(output={"status": "error", "message": str(exc), "candles": []})
        return NodeExecutionResult(output={
            "status": "success", "symbol": tick.symbol, "timeframe": timeframe, "candles": records(df),
        })
