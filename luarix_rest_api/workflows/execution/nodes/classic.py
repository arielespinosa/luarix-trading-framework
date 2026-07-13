import pandas_luarix  # noqa: F401  (import registra el accessor df.indicators)

from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import json_safe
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
        df = state.df.indicators.bb50(length=length, std=std)
        last = df.iloc[-1]
        output = {
            "upper": json_safe(last["upper"]),
            "middle": json_safe(last["middle"]),
            "lower": json_safe(last["lower"]),
            "close": json_safe(last["close"]),
        }
        return NodeExecutionResult(output=output, context_key=self.context_key)
