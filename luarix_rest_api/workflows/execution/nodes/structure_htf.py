"""Estructura de timeframe superior anclada al calendario -- semestre/año en
curso. Puerto de entrada declarado en el catálogo (`inputs: []`) solo por
estética visual del builder (no gatea nada, ver docstrings de cada
executor): a diferencia de una señal, "cuál es el rango del año en curso"
no depende de que algo "dispare" -- se recalcula siempre que el nodo es
alcanzable desde el trigger."""

from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import json_safe, resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _range_for(df, mask) -> dict:
    window = df[mask]
    return {"high": json_safe(window["high"].max()), "low": json_safe(window["low"].min())}


@register_executor
class SemesterRangeExecutor(NodeExecutor):
    """Alto/bajo del semestre calendario vigente (H1=Ene-Jun, H2=Jul-Dic) --
    contexto macro IPDA (ver docs/Estrategia Luis.md), mismo criterio que
    `contexts.py::update_semester_high_and_low` del framework legacy.
    Config `timeframe` (default "1d") vía `resolve_df`."""

    type_key = "semester-range"
    context_key = "htf_structure"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state, default_timeframe="1d")
        tick_time = state.tick.open_time
        semester_start_month = 1 if tick_time.month <= 6 else 7
        mask = (df["date"].dt.year == tick_time.year) & (df["date"].dt.month >= semester_start_month)
        output = _range_for(df, mask)
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class YearlyRangeExecutor(NodeExecutor):
    """Alto/bajo del año calendario vigente -- mismo criterio que
    `contexts.py::update_annual_high_and_low` del framework legacy."""

    type_key = "yearly-range"
    context_key = "htf_structure"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state, default_timeframe="1d")
        tick_time = state.tick.open_time
        mask = df["date"].dt.year == tick_time.year
        output = _range_for(df, mask)
        return NodeExecutionResult(output=output, context_key=self.context_key)
