import pandas_luarix  # noqa: F401  (import registra el accessor df.smc)

from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import records as _records
from workflows.execution.nodes._shared import resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class EqualHighExecutor(NodeExecutor):
    type_key = "equal-high"
    context_key = "equal_levels"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        groups = resolve_df(node, state).smc.equal_high()
        output = [record for group in groups for record in _records(group)]
        return NodeExecutionResult(output=output, context_key=self.context_key, groups=groups)


@register_executor
class EqualLowExecutor(NodeExecutor):
    type_key = "equal-low"
    context_key = "equal_levels"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        groups = resolve_df(node, state).smc.equal_low()
        output = [record for group in groups for record in _records(group)]
        return NodeExecutionResult(output=output, context_key=self.context_key, groups=groups)


@register_executor
class BullishOrderBlockExecutor(NodeExecutor):
    type_key = "bullish-ob"
    context_key = "order_blocks"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        atr_period = int(node.config.get("atr_period", 200))
        df = resolve_df(node, state).smc.bullish_order_block(length=length, atr_period=atr_period)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class BearishOrderBlockExecutor(NodeExecutor):
    type_key = "bearish-ob"
    context_key = "order_blocks"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        atr_period = int(node.config.get("atr_period", 200))
        df = resolve_df(node, state).smc.bearish_order_block(length=length, atr_period=atr_period)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class SwingHighExecutor(NodeExecutor):
    type_key = "swing-high"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.swing_high(length=length)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class SwingLowExecutor(NodeExecutor):
    type_key = "swing-low"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.swing_low(length=length)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class BosExecutor(NodeExecutor):
    type_key = "bos"
    context_key = "structure_events"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.bos_choch(length=length)
        return NodeExecutionResult(output=_records(df[df["structure_type"] == "BOS"]), context_key=self.context_key)


@register_executor
class ChochExecutor(NodeExecutor):
    type_key = "choch"
    context_key = "structure_events"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.bos_choch(length=length)
        return NodeExecutionResult(output=_records(df[df["structure_type"] == "CHOCH"]), context_key=self.context_key)


@register_executor
class LiquiditySweepExecutor(NodeExecutor):
    type_key = "liquidity-sweep"
    context_key = "liquidity_sweeps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state).smc.liquidity_sweep()
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class FvgBullishExecutor(NodeExecutor):
    type_key = "fvg-bullish"
    context_key = "fair_value_gaps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state).smc.fair_value_gaps()
        return NodeExecutionResult(output=_records(df[df["direction"] == 1]), context_key=self.context_key)


@register_executor
class FvgBearishExecutor(NodeExecutor):
    type_key = "fvg-bearish"
    context_key = "fair_value_gaps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state).smc.fair_value_gaps()
        return NodeExecutionResult(output=_records(df[df["direction"] == -1]), context_key=self.context_key)
