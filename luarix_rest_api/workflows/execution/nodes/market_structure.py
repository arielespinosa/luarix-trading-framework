"""HH/LL: swing-high/swing-low filtered to just the rows that classify as a
Higher High / Lower Low when compared to the PREVIOUS same-side swing in
this pass's window -- same comparison `indicator_persistence.py::
_persist_swing_side` already uses for persisted Swing rows (this is a
stateless per-pass recompute, not cross-run persistence, same convention
every other detector executor here follows). HL/LH are deliberately NOT
activated (literal scope decision, not full HH/HL/LH/LL symmetry).

Trend: current structural trend direction as of the latest bar, derived
from `.smc.bos_choch()`'s last event."""

import pandas_luarix  # noqa: F401  (import registra el accessor df.smc)

from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import json_safe, records as _records, resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _filter_by_swing_classification(df, price_col: str, *, higher: bool):
    """`df` = swing_high()/swing_low() output, chronologically ordered. Keeps
    rows whose level is higher (HH) / lower (LL) than the PREVIOUS row's
    level -- the first row in the window has no previous same-side swing to
    compare against, so it's excluded (mirrors `_persist_swing_side` leaving
    `swing_type=None` for a side's first-ever persisted swing)."""
    if df.empty:
        return df
    levels = df[price_col].to_numpy()
    keep = [False] * len(levels)
    for i in range(1, len(levels)):
        keep[i] = levels[i] > levels[i - 1] if higher else levels[i] < levels[i - 1]
    return df[keep]


@register_executor
class HhExecutor(NodeExecutor):
    type_key = "hh"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 5))
        df = resolve_df(node, state).smc.swing_high(length=length)
        df = _filter_by_swing_classification(df, "high", higher=True)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class LlExecutor(NodeExecutor):
    type_key = "ll"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 5))
        df = resolve_df(node, state).smc.swing_low(length=length)
        df = _filter_by_swing_classification(df, "low", higher=False)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class StructureTrendExecutor(NodeExecutor):
    type_key = "structure-trend"
    context_key = "structure_trend"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state).smc.bos_choch()
        if df.empty:
            output = {"direction": "ranging", "structure_type": None, "time": None}
        else:
            last = df.iloc[-1]
            output = {
                "direction": "bullish" if int(last["direction"]) == 1 else "bearish",
                "structure_type": last["structure_type"],
                "time": json_safe(last.name),
            }
        return NodeExecutionResult(output=output, context_key=self.context_key)
