from unittest import TestCase

from workflows.execution.nodes._shared import resolve_trade_side
from workflows.execution.types import ExecutionState, NodeExecutionResult


class _FakeExecutedNode:
    def __init__(self, type_id, config=None):
        self.type_id = type_id
        self.config = config or {}


class _FakeStrategy:
    def __init__(self, side):
        self.side = side


class _FakeGraph:
    def __init__(self, side):
        self.strategy = _FakeStrategy(side)


class _FakeRun:
    def __init__(self, side):
        self.graph = _FakeGraph(side)


def _state(node_outputs=None, executed_nodes=None, strategy_side="BUY"):
    return ExecutionState(
        tick=None,
        df=None,
        run=_FakeRun(strategy_side),
        node_outputs=node_outputs or {},
        executed_nodes=executed_nodes or {},
    )


class ResolveTradeSideTests(TestCase):
    def test_no_entry_condition_nodes_falls_back_to_strategy_side(self):
        state = _state(strategy_side="SELL")
        self.assertEqual(resolve_trade_side(state), "SELL")

    def test_single_long_entry_condition_fired_returns_buy(self):
        state = _state(
            node_outputs={1: NodeExecutionResult(output=True)},
            executed_nodes={1: _FakeExecutedNode("entry-condition", {"side": "long"})},
            strategy_side="SELL",
        )
        self.assertEqual(resolve_trade_side(state), "BUY")

    def test_single_short_entry_condition_fired_returns_sell(self):
        state = _state(
            node_outputs={1: NodeExecutionResult(output=True)},
            executed_nodes={1: _FakeExecutedNode("entry-condition", {"side": "short"})},
            strategy_side="BUY",
        )
        self.assertEqual(resolve_trade_side(state), "SELL")

    def test_entry_condition_config_defaults_side_to_long(self):
        state = _state(
            node_outputs={1: NodeExecutionResult(output=True)},
            executed_nodes={1: _FakeExecutedNode("entry-condition", {})},
            strategy_side="SELL",
        )
        self.assertEqual(resolve_trade_side(state), "BUY")

    def test_entry_condition_not_fired_falls_back_to_strategy_side(self):
        state = _state(
            node_outputs={1: NodeExecutionResult(output=False)},
            executed_nodes={1: _FakeExecutedNode("entry-condition", {"side": "long"})},
            strategy_side="SELL",
        )
        self.assertEqual(resolve_trade_side(state), "SELL")

    def test_multiple_fired_entry_conditions_is_ambiguous_falls_back(self):
        state = _state(
            node_outputs={
                1: NodeExecutionResult(output=True),
                2: NodeExecutionResult(output=True),
            },
            executed_nodes={
                1: _FakeExecutedNode("entry-condition", {"side": "long"}),
                2: _FakeExecutedNode("entry-condition", {"side": "short"}),
            },
            strategy_side="SELL",
        )
        self.assertEqual(resolve_trade_side(state), "SELL")

    def test_non_entry_condition_nodes_are_ignored(self):
        state = _state(
            node_outputs={1: NodeExecutionResult(output=True)},
            executed_nodes={1: _FakeExecutedNode("market-order", {"side": "short"})},
            strategy_side="BUY",
        )
        self.assertEqual(resolve_trade_side(state), "BUY")
