from workflows.execution.base import NodeExecutor
from workflows.execution.context_ns import internal_ns
from workflows.execution.nodes._shared import _upstream_triggered
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class FractalKillSwitchExecutor(NodeExecutor):
    """Kill-switch persistente del rango macro (Fractal institucional/IPDA)
    elegido a mano para ESTE nodo -- `high`/`low` son params propios del
    NodeDefinition "fractal" (categoría smart-money), no un atributo de
    Strategy: una estrategia IPDA es una instancia de Strategy como cualquier
    otra, el contexto macro vive en el grafo.

    Si una vela rompe el rango high/low configurado, se apaga la estrategia
    PARA SIEMPRE (`context_data["_internal"]["_kill_switch_triggered"]`,
    nunca se resetea) -- mismo comportamiento que `tick_broke_fractal()` +
    `feed.stop()` del framework legacy (`strategy_conditions.py`), portado acá
    sin importar ese módulo (no acoplar el motor de nodos al framework raíz).

    Sin `high`/`low` configurados en el nodo, nunca bloquea (`output=True`
    siempre) -- una estrategia sin kill-switch elegido a mano simplemente no
    lo tiene. Debe conectarse EN SERIE antes de las señales de entrada (mismo
    criterio que `max-trades`): en paralelo, `_upstream_triggered` (OR)
    dejaría pasar la señal igual."""

    type_key = "fractal"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        internal = internal_ns(state.run.context_data)
        if internal.get("_kill_switch_triggered"):
            return NodeExecutionResult(output=False)

        high = node.config.get("high")
        low = node.config.get("low")
        if high is None or low is None:
            return NodeExecutionResult(output=True)

        tick = state.tick
        if tick.high > high or tick.low < low:
            internal["_kill_switch_triggered"] = True
            return NodeExecutionResult(output=False)

        return NodeExecutionResult(output=True)


@register_executor
class MaxOpenPositionsExecutor(NodeExecutor):
    """Bloquea nuevas entradas si ya hay >= `value` (NodeDefinition
    "max-trades") posiciones abiertas. SOLO funciona hoy para backtesting
    (ver PaperBacktestRunner._on_execution_report, que mantiene
    `_open_positions_count` en context_data) -- en vivo no hay todavía un
    contador equivalente porque las órdenes en vivo no están conectadas a un
    broker real.

    Debe conectarse EN SERIE antes del nodo de entrada (señal -> max-trades
    -> market-order), NUNCA en paralelo: `_upstream_triggered` (usado por
    market-order/limit-order/stop-loss/take-profit) dispara con que
    CUALQUIER upstream sea truthy (OR), así que una señal conectada en
    paralelo bastaría para disparar la orden sin pasar por este gate."""

    type_key = "max-trades"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=False)
        max_positions = int(node.config.get("value", 5))
        open_count = internal_ns(state.run.context_data).get("_open_positions_count", 0)
        return NodeExecutionResult(output=open_count < max_positions)
