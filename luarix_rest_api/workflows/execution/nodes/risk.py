from workflows.execution.base import NodeExecutor
from workflows.execution.context_ns import internal_ns
from workflows.execution.nodes._shared import _upstream_triggered, upstream_value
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


@register_executor
class MaxFilledOperationsExecutor(NodeExecutor):
    """Gate de riesgo con puertos true/false (como IF, ver
    `engine.py::_should_skip_node` -- ahora data-driven sobre puertos
    true/false, no hardcodeado a tipos de nodo): cuenta la longitud de la
    lista conectada a su entrada (típicamente "Open Positions") contra un
    umbral configurable. `true` = LIBRE para operar (count < umbral);
    `false` = BLOQUEADO (límite alcanzado, hay que esperar).

    A diferencia de `max-trades` (contador implícito `_open_positions_count`,
    solo disponible en backtest), este nodo lee su entrada EXPLÍCITAMENTE
    cableada vía `upstream_value` -- funciona igual en vivo y backtest porque
    no depende de ese contador, sino de lo que el usuario conecte (p. ej.
    Open Positions, que sí lee `state.broker.state` en ambos modos).

    Este nodo NO termina la estrategia: el motor poda la rama que no
    corresponde, la otra sigue corriendo con normalidad -- a diferencia de
    max-trades (gate en serie, sin ramas).

    Entrada NO cableada -> count 0 -> `true` (transparente/fail-open, para no
    bloquear silenciosamente una estrategia mal armada); se anota en el
    output para que se vea en el tab Logs por qué."""

    type_key = "max-filled-operations"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        threshold = int(node.config.get("value", 1))
        upstream = upstream_value(node, state)
        if isinstance(upstream, (list, tuple)):
            count, note = len(upstream), None
        elif upstream is None:
            count, note = 0, "no upstream list wired"
        else:
            count, note = 1, f"upstream is {type(upstream).__name__}, not a list"
        free = count < threshold
        return NodeExecutionResult(output={
            "result": free, "count": count, "threshold": threshold, "note": note,
        })
