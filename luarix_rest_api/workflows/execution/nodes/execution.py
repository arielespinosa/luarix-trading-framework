from app.core.models.orders import OrderRequest, OrderType
from app.core.models.signals import Side
from strategy_conditions import calc_quantity
from workflows.execution.base import NodeExecutor
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult

# calc_quantity exige 0 < percent < 1 estricto — 0.99 es la aproximación a
# "toda la posición" que permite reusarla tal cual (ver plan: sin tranching).
FULL_POSITION_PERCENT = 0.99


def _upstream_triggered(node, state: ExecutionState) -> bool:
    """El motor no poda el sub-grafo según resultados condicionales (sin
    if/switch reales) — los nodos de ejecución se auto-gatillan mirando si
    el nodo conectado a su entrada produjo algo accionable (ver plan,
    sección "Alcance explícito")."""
    for edge in node.incoming_edges.all():
        upstream = state.node_outputs.get(edge.source_node_id)
        if upstream is not None and upstream.output:
            return True
    return False


def _compute_exit_level(node, state: ExecutionState, direction: int) -> float:
    """direction=-1 (stop-loss, en contra) / +1 (take-profit, a favor).
    Simplificación deliberada de esta sesión: sin ATR real, "rr" y
    "structure-atr" caen al mismo cálculo por porcentaje que "percent"."""
    cfg = node.config
    kind = cfg.get("type", "percent")
    value = float(cfg.get("value", 2))
    strategy = state.run.graph.strategy
    is_buy = strategy.side == Side.BUY.value
    price = float(state.tick.close)

    if kind == "price":
        return value

    pct = value / 100
    sign = 1 if is_buy else -1
    return price * (1 + sign * direction * pct)


@register_executor
class MarketOrderExecutor(NodeExecutor):
    """Sin params funcionales en el catálogo — el lado sale de
    Strategy.side (estático para toda la corrida, ver plan)."""

    type_key = "market-order"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=None)

        strategy = state.run.graph.strategy
        price = float(state.tick.close)
        quantity = calc_quantity(price, strategy.capital, FULL_POSITION_PERCENT)
        # PaperBroker.place_order() siempre crea una orden LIMIT internamente
        # (ver app/brokers/paper.py) — hay que pasar price explícito o
        # _filled() rompe con order.price=None.
        order = OrderRequest(
            symbol=strategy.symbol_id, side=Side(strategy.side), quantity=quantity,
            order_type=OrderType.MARKET, price=price,
        )
        ack, _ = state.broker.place_order(order)
        return NodeExecutionResult(output={"exchange_order_id": ack.exchange_order_id, "quantity": quantity})


@register_executor
class LimitOrderExecutor(NodeExecutor):
    type_key = "limit-order"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=None)

        strategy = state.run.graph.strategy
        price = float(node.config.get("price") or state.tick.close)
        quantity = calc_quantity(price, strategy.capital, FULL_POSITION_PERCENT)
        order = OrderRequest(
            symbol=strategy.symbol_id, side=Side(strategy.side), quantity=quantity,
            order_type=OrderType.LIMIT, price=price,
        )
        ack, _ = state.broker.place_order(order)
        return NodeExecutionResult(output={"exchange_order_id": ack.exchange_order_id, "quantity": quantity})


@register_executor
class StopLossExecutor(NodeExecutor):
    """Solo calcula y guarda el nivel en context_data — el OCO real se
    coloca cuando la orden de entrada efectivamente llena (ver
    PaperBacktestRunner._on_execution_report), no en este mismo pase, para
    no dejar la salida activa antes de tener posición abierta."""

    type_key = "stop-loss"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=None)
        level = _compute_exit_level(node, state, direction=-1)
        state.run.context_data["_pending_stop_loss"] = level
        return NodeExecutionResult(output=level)


@register_executor
class TakeProfitExecutor(NodeExecutor):
    """Mismo esquema que StopLossExecutor — solo calcula y guarda el nivel."""

    type_key = "take-profit"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=None)
        level = _compute_exit_level(node, state, direction=1)
        state.run.context_data["_pending_take_profit"] = level
        return NodeExecutionResult(output=level)
