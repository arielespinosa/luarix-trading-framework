from unittest import TestCase
from unittest.mock import MagicMock, patch

import pandas as pd

from workflows.execution.nodes.events import OnStartExecutor
from workflows.tests._fakes import FakeNode, make_state


class OnStartExecutorTests(TestCase):
    def test_always_returns_truthy_output(self):
        result = OnStartExecutor().execute(FakeNode(), make_state())
        self.assertIs(result.output, True)


class _FakeQuerySet:
    def __init__(self, items):
        self._items = items

    def filter(self, **kwargs):
        matches = [i for i in self._items if all(getattr(i, k, None) == v for k, v in kwargs.items())]
        return _FakeQuerySet(matches)

    def first(self):
        return self._items[0] if self._items else None


class _FakeWorkflowNode:
    def __init__(self, type_id, config=None):
        self.type_id = type_id
        self.config = config or {}


class _FakeStrategy:
    def __init__(self, symbol="BTCUSDT"):
        self.symbol = symbol
        # `dispatch.py::dispatch_on_start` lee `.symbol_id` (el accessor de FK
        # cruda de Django, ver `Strategy.symbol`) -- en el modelo real,
        # `Instrument.symbol` es la propia PK, así que `symbol_id` es el mismo
        # string que `.symbol` acá.
        self.symbol_id = symbol
        self.owner = None


class _FakeGraph:
    def __init__(self, nodes, symbol="BTCUSDT"):
        self.nodes = _FakeQuerySet(nodes)
        self.strategy = _FakeStrategy(symbol)


def _sample_history_df():
    return pd.DataFrame([
        {"date": pd.Timestamp("2024-01-01"), "open": 1, "high": 2, "low": 0.5, "close": 1.5,
         "volume": 100, "close_time": pd.Timestamp("2024-01-01T01:00:00")},
    ])


class DispatchOnStartTests(TestCase):
    def test_no_on_start_node_is_a_no_op(self):
        from workflows.execution.dispatch import dispatch_on_start

        graph = _FakeGraph(nodes=[])
        with patch("workflows.execution.dispatch.get_recent_history") as mock_history:
            dispatch_on_start(graph, run=MagicMock())
        mock_history.assert_not_called()

    def test_no_candle_data_yet_skips_gracefully(self):
        from workflows.execution.dispatch import dispatch_on_start

        trigger = _FakeWorkflowNode("on-start")
        graph = _FakeGraph(nodes=[trigger])
        with patch("workflows.execution.dispatch.get_recent_history", return_value=pd.DataFrame()) as mock_history, \
             patch("workflows.execution.dispatch.WorkflowEngine") as mock_engine_cls:
            dispatch_on_start(graph, run=MagicMock())
        mock_history.assert_called_once()
        mock_engine_cls.assert_not_called()

    def test_fires_engine_execute_once_with_real_data(self):
        from workflows.execution.dispatch import dispatch_on_start

        trigger = _FakeWorkflowNode("on-start")
        graph = _FakeGraph(nodes=[trigger])
        run = MagicMock()
        mock_engine = MagicMock()

        with patch("workflows.execution.dispatch.get_recent_history", return_value=_sample_history_df()), \
             patch("workflows.execution.dispatch.WorkflowEngine", return_value=mock_engine), \
             patch("workflows.execution.dispatch.persist_smc_elements") as mock_persist, \
             patch("workflows.execution.dispatch.curate_and_append_logs") as mock_curate:
            dispatch_on_start(graph, run)

        mock_engine.execute.assert_called_once()
        args, _ = mock_engine.execute.call_args
        self.assertIs(args[0], run)
        self.assertIs(args[1], trigger)
        mock_persist.assert_called_once()
        mock_curate.assert_called_once()

    def test_uses_on_candle_timeframe_when_present(self):
        from workflows.execution.dispatch import dispatch_on_start

        trigger = _FakeWorkflowNode("on-start")
        on_candle = _FakeWorkflowNode("on-candle", config={"timeframe": "4h"})
        graph = _FakeGraph(nodes=[trigger, on_candle])

        with patch("workflows.execution.dispatch.get_recent_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.dispatch.WorkflowEngine", return_value=MagicMock()), \
             patch("workflows.execution.dispatch.persist_smc_elements"), \
             patch("workflows.execution.dispatch.curate_and_append_logs"):
            dispatch_on_start(graph, run=MagicMock())

        _, kwargs = mock_history.call_args
        args = mock_history.call_args.args
        timeframe_used = args[1] if len(args) > 1 else kwargs.get("timeframe")
        self.assertEqual(timeframe_used, "4h")

    def test_defaults_to_1h_without_an_on_candle_node(self):
        from workflows.execution.dispatch import dispatch_on_start

        trigger = _FakeWorkflowNode("on-start")
        graph = _FakeGraph(nodes=[trigger])

        with patch("workflows.execution.dispatch.get_recent_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.dispatch.WorkflowEngine", return_value=MagicMock()), \
             patch("workflows.execution.dispatch.persist_smc_elements"), \
             patch("workflows.execution.dispatch.curate_and_append_logs"):
            dispatch_on_start(graph, run=MagicMock())

        args = mock_history.call_args.args
        timeframe_used = args[1] if len(args) > 1 else mock_history.call_args.kwargs.get("timeframe")
        self.assertEqual(timeframe_used, "1h")

    def test_as_of_none_uses_timezone_now(self):
        """Sin `as_of` (todo llamador en vivo hoy) el comportamiento no
        cambia -- sigue usando `timezone.now()` como referencia."""
        from workflows.execution.dispatch import dispatch_on_start

        trigger = _FakeWorkflowNode("on-start")
        graph = _FakeGraph(nodes=[trigger])

        with patch("workflows.execution.dispatch.get_recent_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.dispatch.WorkflowEngine", return_value=MagicMock()), \
             patch("workflows.execution.dispatch.persist_smc_elements"), \
             patch("workflows.execution.dispatch.curate_and_append_logs"), \
             patch("workflows.execution.dispatch.timezone") as mock_timezone:
            sentinel_now = object()
            mock_timezone.now.return_value = sentinel_now
            dispatch_on_start(graph, run=MagicMock())

        kwargs = mock_history.call_args.kwargs
        self.assertIs(kwargs.get("upto"), sentinel_now)

    def test_as_of_provided_is_used_as_reference_time(self):
        """El caller de backtest (`paper_runner.py`) pasa `run.start_time` --
        On Start debe ver el historial hasta ESE punto, no "ahora"."""
        from workflows.execution.dispatch import dispatch_on_start

        trigger = _FakeWorkflowNode("on-start")
        graph = _FakeGraph(nodes=[trigger])
        backtest_start = pd.Timestamp("2023-06-01T00:00:00Z")

        with patch("workflows.execution.dispatch.get_recent_history", return_value=_sample_history_df()) as mock_history, \
             patch("workflows.execution.dispatch.WorkflowEngine", return_value=MagicMock()), \
             patch("workflows.execution.dispatch.persist_smc_elements"), \
             patch("workflows.execution.dispatch.curate_and_append_logs"), \
             patch("workflows.execution.dispatch.timezone") as mock_timezone:
            dispatch_on_start(graph, run=MagicMock(), as_of=backtest_start)

        mock_timezone.now.assert_not_called()
        kwargs = mock_history.call_args.kwargs
        self.assertIs(kwargs.get("upto"), backtest_start)
