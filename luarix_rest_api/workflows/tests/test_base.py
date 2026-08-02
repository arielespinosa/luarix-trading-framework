"""`NodeExecutor.execute_backtest()` -- por defecto, idéntico a `execute()`
(ver `base.py`). La mayoría de los 65 executors registrados no lo
sobreescriben; este test cubre ese default en aislamiento, sin depender de
ningún executor real. Para el despacho real de `engine.py` eligiendo entre
`execute()`/`execute_backtest()` según `run_mode`, ver
`test_execute_modes.py::ExecuteBacktestDispatchTests`."""

from unittest import TestCase

from workflows.execution.base import NodeExecutor
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.tests._fakes import FakeRun


class _OnlyExecuteOverridden(NodeExecutor):
    """No sobreescribe `execute_backtest()` a propósito -- es el caso normal
    (indicadores, lógica, riesgo): nada distinto entre backtest y en vivo."""

    type_key = "__test_only_execute__"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        return NodeExecutionResult(output={"ran": "execute", "node": node})


class ExecuteBacktestDefaultTests(TestCase):
    def test_default_execute_backtest_delegates_to_execute(self):
        executor = _OnlyExecuteOverridden()
        state = ExecutionState(tick=None, df=None, run=FakeRun())
        node = object()

        via_execute = executor.execute(node, state)
        via_execute_backtest = executor.execute_backtest(node, state)

        self.assertEqual(via_execute.output, via_execute_backtest.output)
        self.assertEqual(via_execute_backtest.output["ran"], "execute")
