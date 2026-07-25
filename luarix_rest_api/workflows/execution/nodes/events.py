from marketdata.synthetic_timeframes import is_synthetic_timeframe
from workflows.execution.base import NodeExecutor
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class OnTickExecutor(NodeExecutor):
    """Trivial: expone el tick actual como salida para el resto del grafo."""

    type_key = "on-tick"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(
            output={
                "symbol": state.tick.symbol,
                "open_time": state.tick.open_time.isoformat(),
                "close": state.tick.close,
            }
        )


@register_executor
class OnCandleExecutor(NodeExecutor):
    """Igual que OnTickExecutor — sin esto el trigger queda SKIPPED y no
    produce output para nodos conectados directo a él (ver docs/plans/bugs.md).
    Passthrough COMPLETO de `state.tick` (no solo symbol/open_time/close) --
    el frontend (`lib/run-store.ts`) reusa este mismo output para alimentar
    el chart de velas real y las sparklines de indicadores del builder, en
    vez de un fetch de mercado aparte (Yahoo Finance) desconectado del
    símbolo/broker real de la estrategia."""

    type_key = "on-candle"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(
            output={
                "symbol": state.tick.symbol,
                "timeframe": state.tick.timeframe,
                "open_time": state.tick.open_time.isoformat(),
                "open": state.tick.open,
                "high": state.tick.high,
                "low": state.tick.low,
                "close": state.tick.close,
                "volume": state.tick.volume,
            }
        )

    def validate(self, node, graph) -> list[str]:
        """3M/6M/12M (`marketdata/synthetic_timeframes.py`) son sintéticas --
        se sirven resampleando "1M" bajo demanda para LECTURAS (Get
        Candles/backtest/chart), pero no hay ningún feed en vivo (websocket
        ni polling, ver `marketdata/services.py::get_live_feed_for`) capaz
        de "disparar" un cierre real de trimestre/semestre/año -- solo
        broker-native hasta "1M". El frontend ya no las ofrece como opción
        acá, esto es la salvaguarda del lado del servidor para un grafo
        importado/editado a mano."""
        timeframe = node.config.get("timeframe")
        if timeframe and is_synthetic_timeframe(timeframe):
            return [
                f"'{timeframe}' es una temporalidad sintética (derivada de velas 1M) -- "
                "no se puede usar como disparador en vivo, solo para leer velas históricas "
                "(nodo Get Candles, backtesting, chart)."
            ]
        return []


@register_executor
class ManualTriggerExecutor(NodeExecutor):
    """Trivial: siempre truthy — un disparo manual no trae payload propio."""

    type_key = "manual-trigger"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=True)


@register_executor
class OnStartExecutor(NodeExecutor):
    """Trivial, igual que ManualTriggerExecutor -- el disparo real (una sola
    vez, solo en un deploy fresco, nunca en un resume) lo hace
    `execution/dispatch.py::dispatch_on_start`, llamado desde
    `execution/lifecycle.py`. Este executor no necesita saber nada de eso,
    solo produce un output truthy como cualquier otro trigger sin payload
    propio."""

    type_key = "on-start"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output=True)
