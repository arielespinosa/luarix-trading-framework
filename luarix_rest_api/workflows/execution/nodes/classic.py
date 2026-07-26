import pandas_luarix  # noqa: F401  (import registra el accessor df.indicators)

from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import (
    filter_recent,
    json_safe,
    recent_cutoff,
    records as _records,
    resolve_df,
)
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class BollingerBandsExecutor(NodeExecutor):
    """Snapshot de la ÚLTIMA vela (no la serie completa) — mismo criterio que
    OnCandleExecutor/StopLossExecutor: un valor por pasada. El cálculo real
    ya existe en pandas_luarix (usa pandas_ta_classic internamente); acá solo
    se conecta el nodo a él. Sin modelo de elemento en `indicators` a
    propósito (ver indicators/models/classic.py::BB50Config) — es una serie
    densa, no un evento discreto."""

    type_key = "bollinger-bands"
    context_key = "indicators"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("period", 20))
        std = float(node.config.get("stdDev", 2))
        df = resolve_df(node, state).indicators.bb50(length=length, std=std)
        last = df.iloc[-1]
        output = {
            "upper": json_safe(last["upper"]),
            "middle": json_safe(last["middle"]),
            "lower": json_safe(last["lower"]),
            "close": json_safe(last["close"]),
        }
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class EmaExecutor(NodeExecutor):
    """Mismo criterio que BollingerBandsExecutor: snapshot de la última vela."""

    type_key = "ema"
    context_key = "indicators"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("period", 20))
        source = node.config.get("source", "close")
        df = resolve_df(node, state).indicators.ema(length=length, source=source)
        last = df.iloc[-1]
        output = {"ema": json_safe(last["ema"]), "close": json_safe(last["close"])}
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class RsiExecutor(NodeExecutor):
    type_key = "rsi"
    context_key = "indicators"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("period", 14))
        df = resolve_df(node, state).indicators.rsi(length=length)
        last = df.iloc[-1]
        output = {"rsi": json_safe(last["rsi"]), "close": json_safe(last["close"])}
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class StochasticExecutor(NodeExecutor):
    type_key = "stochastic"
    context_key = "indicators"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # Nombres de catálogo (NodeDefinition "stochastic"): kPeriod/dPeriod.
        length = int(node.config.get("kPeriod", 14))
        d_length = int(node.config.get("dPeriod", 3))
        df = resolve_df(node, state).indicators.stochastic_oscillator(length=length, d_length=d_length)
        last = df.iloc[-1]
        output = {
            "slow_k": json_safe(last["slow_k"]),
            "fast_d": json_safe(last["fast_d"]),
            "close": json_safe(last["close"]),
        }
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class AtrExecutor(NodeExecutor):
    type_key = "atr"
    context_key = "indicators"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("period", 14))
        df = resolve_df(node, state).indicators.atr(length=length)
        last = df.iloc[-1]
        output = {"atr": json_safe(last["atr"]), "close": json_safe(last["close"])}
        return NodeExecutionResult(output=output, context_key=self.context_key)


def _divergence_records(node, state: ExecutionState, wanted_types: tuple[str, ...]) -> list[dict]:
    """Compartido por Bullish/BearishDivergenceExecutor -- calcula el
    stochastic internamente (mismo patrón que el endpoint
    /analysis/divergence de fastapi_server) y filtra por tipo. Los puertos
    "a"/"b" del catálogo (NodeDefinition "bullish-divergence"/"bearish-
    divergence") son informativos/visuales -- el cómputo real es
    autocontenido vía config, igual que el resto de los indicadores clásicos."""
    df = resolve_df(node, state)
    source = node.config.get("source", "slow_k")
    stochastic_length = int(node.config.get("stochastic_length", 14))
    stochastic_d_length = int(node.config.get("stochastic_d_length", 3))
    length = int(node.config.get("length", 5))
    stochastic = df.indicators.stochastic_oscillator(length=stochastic_length, d_length=stochastic_d_length)
    result = df.analysis.divergence(indicator=stochastic[source], length=length)
    matching = result[result["divergence_type"].isin(wanted_types)]
    # Solo las divergencias todavía vigentes -- `divergence()` devuelve una
    # fila por evento en TODA la ventana (500 velas), y sin este filtro la
    # lista traía decenas de eventos de hace meses, dejando la señal
    # permanentemente encendida en el Weighted Score. Ver `recent_cutoff`.
    return _records(filter_recent(matching, recent_cutoff(df, node)))


@register_executor
class BullishDivergenceExecutor(NodeExecutor):
    type_key = "bullish-divergence"
    context_key = "divergence"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        output = _divergence_records(node, state, ("regular_bullish", "hidden_bullish"))
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class BearishDivergenceExecutor(NodeExecutor):
    type_key = "bearish-divergence"
    context_key = "divergence"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        output = _divergence_records(node, state, ("regular_bearish", "hidden_bearish"))
        return NodeExecutionResult(output=output, context_key=self.context_key)
