"""`PositionManager` -- dueño de la lógica de "órdenes independientes"
(Entry+TP+SL como 3 `Order` propias, ver `workflows/models/trade.py`), el
camino PARALELO a OCO que un grafo/nodo puede elegir explícitamente vía
`order_mode="independent"`. OCO sigue existiendo sin cambios.

Broker-agnóstico a propósito (regla del proyecto): solo llama a
`Broker.place_order()`/`Broker.cancel_order()`, los dos métodos abstractos
que YA existen e implementa todo broker funcional -- nunca ramifica por tipo
de broker concreto. Ver el plan de "Trade: Entry+TP+SL"."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils import timezone

from app.brokers.base import Broker
from app.core.models.orders import OrderRequest
from app.core.models.orders import OrderType as CoreOrderType
from app.core.models.signals import Side
from brokers.models.order import OrderStatusChoices
from core.choices import SideChoices
from workflows.models.trade import Order, OrderRole, Trade, TradeExitReasonChoices, TradeStatus

if TYPE_CHECKING:
    from workflows.models import WorkflowNode, WorkflowRun


def _opposite_side(side: str) -> Side:
    return Side.SELL if side == SideChoices.BUY else Side.BUY


def create_pending_trade(
    run: "WorkflowRun",
    *,
    symbol: str,
    side: str,
    quantity: float,
    entry_price: float | None,
    entry_client_order_id: str,
    entry_exchange_order_id: str | None,
    entry_order_type: str = "LIMIT",
    node: "WorkflowNode | None" = None,
    tranche_group_key: str | None = None,
) -> Trade:
    """Crea el `Trade` en PENDING + su `Order(role=ENTRY)` asociado, en el
    momento en que se coloca la orden de entrada -- todavía no hay TP/SL.

    Idempotente por `entry_exchange_order_id`: `stop-loss` y `take-profit`
    (dos nodos separados para el mismo par de salida, ver `execution.py`)
    pueden ambos llamar esto en la misma pasada -- solo la primera llamada
    crea la fila, la segunda encuentra la ya creada y la devuelve tal cual.

    `entry_client_order_id` llega de los callers como el id de orden crudo
    que el broker (real o `PaperBroker`) generó para ESTA pasada -- para
    `PaperBroker` eso es un entero secuencial que arranca en 1 en cada
    `WorkflowRun` nuevo (`app/brokers/paper.py::EngineState.next_order_id`),
    así que el mismo valor se repite entre corridas distintas. `Order.
    client_order_id` es único a nivel de TABLA (no por run), así que
    guardarlo crudo revienta con un `IntegrityError` de clave duplicada en
    cuanto una estrategia se corre más de una vez (bug real, atrapado
    corriendo Execute Cascade repetidas veces sobre la misma estrategia
    recién sembrada). Prefijar con `run.pk` (único de verdad en toda la
    tabla) lo hace único sin tocar el broker ni el chequeo de idempotencia
    de arriba, que sigue usando `entry_exchange_order_id` sin prefijo."""
    entry_client_order_id = f"run{run.pk}-{entry_client_order_id}"
    if entry_exchange_order_id:
        existing = Trade.objects.filter(
            workflow_run=run, orders__role=OrderRole.ENTRY, orders__exchange_order_id=entry_exchange_order_id,
        ).first()
        if existing is not None:
            return existing

    trade = Trade.objects.create(
        workflow_run=run,
        strategy=run.graph.strategy,
        symbol=symbol,
        side=side,
        status=TradeStatus.PENDING,
        quantity=quantity,
        entry_price=entry_price,
        entry_node=node,
        tranche_group_key=tranche_group_key,
        signal_time=timezone.now(),
    )
    Order.objects.create(
        trade=trade,
        role=OrderRole.ENTRY,
        symbol=symbol,
        side=side,
        order_type=entry_order_type,
        quantity=quantity,
        price=entry_price,
        client_order_id=entry_client_order_id,
        exchange_order_id=entry_exchange_order_id,
    )
    return trade


def open_independent_trade(run: "WorkflowRun", broker: Broker, trade: Trade, tp_price: float, sl_price: float) -> Trade:
    """La entrada de `trade` llenó -- coloca TP (LIMIT) y SL (STOP_LOSS_LIMIT)
    como órdenes independientes (lado opuesto al de la entrada, mismo
    criterio que ya usa la colocación reactiva de OCO en
    `PaperBacktestRunner._on_execution_report`), y pasa el Trade a ACTIVE."""
    exit_side = _opposite_side(trade.side)
    quantity = trade.quantity or 0.0

    tp_request = OrderRequest(
        symbol=trade.symbol, side=exit_side, quantity=quantity,
        order_type=CoreOrderType.LIMIT, price=tp_price,
    )
    tp_ack, _ = broker.place_order(tp_request)
    Order.objects.create(
        trade=trade, role=OrderRole.TAKE_PROFIT, symbol=trade.symbol, side=exit_side.value,
        order_type=CoreOrderType.LIMIT.value, quantity=quantity, price=tp_price,
        client_order_id=tp_request.client_order_id, exchange_order_id=tp_ack.exchange_order_id,
    )

    sl_request = OrderRequest(
        symbol=trade.symbol, side=exit_side, quantity=quantity,
        order_type=CoreOrderType.STOP_LOSS_LIMIT, price=sl_price, stop_price=sl_price,
    )
    sl_ack, _ = broker.place_order(sl_request)
    Order.objects.create(
        trade=trade, role=OrderRole.STOP_LOSS, symbol=trade.symbol, side=exit_side.value,
        order_type=CoreOrderType.STOP_LOSS_LIMIT.value, quantity=quantity, price=sl_price, stop_price=sl_price,
        client_order_id=sl_request.client_order_id, exchange_order_id=sl_ack.exchange_order_id,
    )

    trade.status = TradeStatus.ACTIVE
    trade.tp_price = tp_price
    trade.sl_price = sl_price
    trade.fill_time = timezone.now()
    trade.save(update_fields=["status", "tp_price", "sl_price", "fill_time"])
    return trade


def _compute_pnl(trade: Trade, exit_price: float) -> tuple[float | None, float | None]:
    if not trade.entry_price or not trade.quantity:
        return None, None
    direction = 1 if trade.side == SideChoices.BUY else -1
    raw_pnl = (exit_price - trade.entry_price) * trade.quantity * direction
    cost = trade.entry_price * trade.quantity
    pnl_pct = (raw_pnl / cost * 100) if cost else 0.0
    return raw_pnl, pnl_pct


def handle_exit_fill(run: "WorkflowRun", broker: Broker, filled_exchange_order_id: str) -> Trade | None:
    """Una orden TP o SL independiente llenó -- cancela la HERMANA (la otra
    orden de salida del mismo Trade) y cierra el Trade. Devuelve `None` si
    `filled_exchange_order_id` no corresponde a ninguna orden TP/SL
    independiente de este `run` (ej. es un fill de OCO, o de otro run)."""
    order = (
        Order.objects.filter(
            trade__workflow_run=run,
            exchange_order_id=str(filled_exchange_order_id),
            role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS],
        )
        .select_related("trade")
        .first()
    )
    if order is None:
        return None

    trade = order.trade
    if trade.status != TradeStatus.ACTIVE:
        # Ya cerrado/cancelado -- no reprocesar (ej. reportes duplicados).
        return trade

    order.status = OrderStatusChoices.FILLED
    order.fill_price = order.price
    order.filled_at = timezone.now()
    order.save(update_fields=["status", "fill_price", "filled_at"])

    sibling = trade.orders.exclude(pk=order.pk).filter(role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS]).first()
    if sibling is not None and sibling.exchange_order_id:
        broker.cancel_order(trade.symbol, sibling.exchange_order_id)
        sibling.status = OrderStatusChoices.CANCELED
        sibling.save(update_fields=["status"])

    is_tp = order.role == OrderRole.TAKE_PROFIT
    exit_price = order.price if is_tp else (order.stop_price or order.price)
    pnl, pnl_pct = _compute_pnl(trade, exit_price)

    trade.status = TradeStatus.CLOSED_TP if is_tp else TradeStatus.CLOSED_SL
    trade.exit_reason = TradeExitReasonChoices.TP if is_tp else TradeExitReasonChoices.SL
    trade.exit_price = exit_price
    trade.exit_time = timezone.now()
    trade.pnl = pnl
    trade.pnl_pct = pnl_pct
    trade.save(update_fields=["status", "exit_reason", "exit_price", "exit_time", "pnl", "pnl_pct"])
    return trade


def cancel_pending_trade(run: "WorkflowRun", broker: Broker, trade: Trade) -> Trade:
    """La entrada de `trade` nunca llenó -- cancela la orden de entrada
    todavía abierta y pasa el Trade a CANCELLED."""
    entry = trade.entry_order
    if entry is not None and entry.exchange_order_id and trade.status == TradeStatus.PENDING:
        broker.cancel_order(trade.symbol, entry.exchange_order_id)
        entry.status = OrderStatusChoices.CANCELED
        entry.save(update_fields=["status"])
    trade.status = TradeStatus.CANCELLED
    trade.save(update_fields=["status"])
    return trade
