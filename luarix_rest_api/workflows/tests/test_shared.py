from unittest import TestCase

from workflows.execution.nodes._shared import resolve_df, resolve_trade_side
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


def _state(node_outputs=None, executed_nodes=None, strategy_side="BUY", df=None):
    return ExecutionState(
        tick=None,
        df=df,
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


class _FakeInEdge:
    def __init__(self, source_node_id, target_port="in"):
        self.source_node_id = source_node_id
        self.target_port = target_port


class _FakeIncomingEdgesQuerySet:
    def __init__(self, edges):
        self._edges = edges

    def all(self):
        return self._edges


class _FakeTargetNode:
    def __init__(self, config=None, incoming_edges=None):
        self.config = config or {}
        self.incoming_edges = _FakeIncomingEdgesQuerySet(incoming_edges or [])


def _candle_record(date, close):
    return {
        "date": date, "open": close - 1, "high": close + 1, "low": close - 2,
        "close": close, "volume": 10, "close_time": date,
    }


class ResolveDfTests(TestCase):
    """SMC/indicadores son agnósticos a temporalidad -- leen lo que llegue
    por su arista "in", nunca su propio `config.timeframe` (nunca fue un
    param oficial de su catálogo). Ver el plan de wiring de velas."""

    def test_no_candles_edge_falls_back_to_state_df(self):
        sentinel_df = object()
        node = _FakeTargetNode()
        state = _state(df=sentinel_df)
        self.assertIs(resolve_df(node, state), sentinel_df)

    def test_stray_config_timeframe_is_ignored_without_a_candles_edge(self):
        """El caso real que motivó este fix: un `config.timeframe` colado
        (nunca oficial) no debe activar ningún fetch a la BD -- solo un
        `get-candles`/`on-candle` conectado por arista puede proveer datos."""
        sentinel_df = object()
        node = _FakeTargetNode(config={"timeframe": "1d"})
        state = _state(df=sentinel_df)
        self.assertIs(resolve_df(node, state), sentinel_df)

    def test_on_candle_edge_returns_state_df(self):
        node = _FakeTargetNode(incoming_edges=[_FakeInEdge(source_node_id=1)])
        sentinel_df = object()
        state = _state(df=sentinel_df, executed_nodes={1: _FakeExecutedNode("on-candle")})
        self.assertIs(resolve_df(node, state), sentinel_df)

    def test_get_candles_edge_returns_reconstructed_dataframe(self):
        candles = [_candle_record("2024-01-01T00:00:00+00:00", 100.0), _candle_record("2024-01-02T00:00:00+00:00", 105.0)]
        node = _FakeTargetNode(incoming_edges=[_FakeInEdge(source_node_id=1)])
        state = _state(
            df=object(),  # nunca debería usarse -- confirma que la arista gana
            executed_nodes={1: _FakeExecutedNode("get-candles")},
            node_outputs={1: NodeExecutionResult(output={"status": "success", "candles": candles})},
        )

        df = resolve_df(node, state)

        self.assertEqual(len(df), 2)
        self.assertEqual(list(df["close"]), [100.0, 105.0])
        self.assertEqual(df.index.name, "date")

    def test_wrong_port_edge_is_ignored(self):
        """Una arista a un puerto que no es "in" (ej. "chart") no cuenta
        como fuente de velas."""
        sentinel_df = object()
        node = _FakeTargetNode(incoming_edges=[_FakeInEdge(source_node_id=1, target_port="chart")])
        state = _state(df=sentinel_df, executed_nodes={1: _FakeExecutedNode("get-candles")})
        self.assertIs(resolve_df(node, state), sentinel_df)

    def test_non_candle_source_edge_is_ignored(self):
        sentinel_df = object()
        node = _FakeTargetNode(incoming_edges=[_FakeInEdge(source_node_id=1)])
        state = _state(df=sentinel_df, executed_nodes={1: _FakeExecutedNode("numeric-threshold")})
        self.assertIs(resolve_df(node, state), sentinel_df)

    def test_multiple_candle_edges_takes_the_first_without_erroring(self):
        candles_a = [_candle_record("2024-01-01T00:00:00+00:00", 111.0)]
        candles_b = [_candle_record("2024-01-01T00:00:00+00:00", 222.0)]
        node = _FakeTargetNode(incoming_edges=[
            _FakeInEdge(source_node_id=1), _FakeInEdge(source_node_id=2),
        ])
        state = _state(
            executed_nodes={1: _FakeExecutedNode("get-candles"), 2: _FakeExecutedNode("get-candles")},
            node_outputs={
                1: NodeExecutionResult(output={"status": "success", "candles": candles_a}),
                2: NodeExecutionResult(output={"status": "success", "candles": candles_b}),
            },
        )

        df = resolve_df(node, state)

        self.assertEqual(list(df["close"]), [111.0])
