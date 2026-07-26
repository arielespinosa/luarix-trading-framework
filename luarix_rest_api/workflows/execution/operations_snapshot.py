from __future__ import annotations

from typing import TYPE_CHECKING

from app.brokers.paper import EngineState, PaperOCO, PaperOrder
from core.choices import SideChoices
from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.models.trade import Order, OrderRole, Trade, TradeStatus

if TYPE_CHECKING:
    from app.brokers.paper import PaperBroker
    from workflows.models import WorkflowRun


def _num(value) -> float | None:
    return float(value) if value is not None else None


def _serialize_pending_order(order: PaperOrder) -> dict:
    return {
        "order_id": order.order_id,
        "client_order_id": order.client_order_id,
        "symbol": order.symbol,
        "side": order.side.value,
        "type": order.type.value,
        "quantity": _num(order.quantity),
        "price": _num(order.price),
        "stop_price": _num(order.stop_price),
        "status": order.status.value,
    }


def _pair_entries_with_ocos(state: EngineState) -> list[tuple[PaperOrder, PaperOCO | None]]:
    """`PaperBroker` doesn't structurally link an entry order to the OCO
    (take-profit/stop-loss pair) placed to protect it — `place_order()` and
    `place_oco_order()` are called independently by separate node executors,
    and `PaperOrder.order_list_id` is only ever set on the OCO's OWN leg
    orders, never on the entry that preceded them. Reconstructed here by
    matching each filled, non-OCO-leg order (an "entry") to the next OCO
    created for the same symbol at or after its fill time, in order — a
    reasonable approximation given this framework's one-position-at-a-time
    node pattern (market/limit-order → take-profit/stop-loss in sequence),
    though it isn't robust to genuinely overlapping concurrent positions on
    the same symbol.

    Only relevant for `order_mode="oco"` (the default/legacy path) —
    `order_mode="independent"` trades have a REAL structural link (`Trade`/
    `Order`, see below) and don't need this heuristic at all."""
    entries = sorted(
        (o for o in state.filled_orders if not o.is_oco_leg),
        key=lambda o: o.transact_time or o.working_time,
    )
    ocos_by_symbol: dict[str, list[PaperOCO]] = {}
    for oco in sorted(state.oco_orders, key=lambda o: o.created_at):
        ocos_by_symbol.setdefault(oco.symbol, []).append(oco)

    cursor: dict[str, int] = {}
    pairs: list[tuple[PaperOrder, PaperOCO | None]] = []
    for entry in entries:
        available = ocos_by_symbol.get(entry.symbol, [])
        idx = cursor.get(entry.symbol, 0)
        matched = available[idx] if idx < len(available) else None
        if matched is not None:
            cursor[entry.symbol] = idx + 1
        pairs.append((entry, matched))
    return pairs


def _exit_leg(oco: PaperOCO) -> tuple[PaperOrder | None, str | None]:
    if oco.tp_order.status.value == "FILLED":
        return oco.tp_order, "TP"
    if oco.sl_order.status.value == "FILLED":
        return oco.sl_order, "SL"
    return None, None


def _serialize_open_position(entry: PaperOrder, oco: PaperOCO | None) -> dict:
    return {
        "entry_id": str(entry.order_id),
        "symbol": entry.symbol,
        "direction": "LONG" if entry.side.value == "BUY" else "SHORT",
        "quantity": _num(entry.quantity),
        "fill_price": _num(entry.fill_price),
        "fill_time": entry.transact_time.isoformat() if entry.transact_time else None,
        "tp_price": _num(oco.tp_order.price) if oco else None,
        "sl_price": _num(oco.sl_order.stop_price) if oco else None,
    }


def _serialize_closed_trade(entry: PaperOrder, oco: PaperOCO) -> dict:
    exit_order, exit_reason = _exit_leg(oco)
    exit_price = _num(exit_order.fill_price) if exit_order else None
    fill_price = _num(entry.fill_price) or 0.0
    quantity = _num(entry.quantity) or 0.0
    direction = "LONG" if entry.side.value == "BUY" else "SHORT"
    pnl = None
    pnl_pct = None
    if exit_price is not None:
        raw_pnl = (exit_price - fill_price) * quantity if direction == "LONG" else (fill_price - exit_price) * quantity
        cost = fill_price * quantity
        pnl = raw_pnl
        pnl_pct = (raw_pnl / cost * 100) if cost else 0.0
    return {
        "entry_id": str(entry.order_id),
        "symbol": entry.symbol,
        "direction": direction,
        "quantity": quantity,
        "fill_price": fill_price,
        "fill_time": entry.transact_time.isoformat() if entry.transact_time else None,
        "tp_price": _num(oco.tp_order.price),
        "sl_price": _num(oco.sl_order.stop_price),
        "exit_price": exit_price,
        "exit_reason": exit_reason,
        "exit_time": exit_order.transact_time.isoformat() if exit_order and exit_order.transact_time else None,
        "pnl": pnl,
        "pnl_pct": pnl_pct,
    }


def _serialize_open_trade(trade: Trade) -> dict:
    """Mismo shape que `_serialize_open_position` (arriba, camino OCO) --
    `order_mode="independent"` no necesita heurística de emparejamiento, el
    `Trade` YA sabe cuál es su entrada/TP/SL por FK real."""
    entry = trade.entry_order
    return {
        "entry_id": entry.exchange_order_id if entry else None,
        "symbol": trade.symbol,
        "direction": "LONG" if trade.side == SideChoices.BUY else "SHORT",
        "quantity": trade.quantity,
        "fill_price": trade.entry_price,
        "fill_time": trade.fill_time.isoformat() if trade.fill_time else None,
        "tp_price": trade.tp_price,
        "sl_price": trade.sl_price,
    }


def _serialize_closed_trade_row(trade: Trade) -> dict:
    """Mismo shape que `_serialize_closed_trade` (camino OCO) -- todos los
    campos ya son columnas directas de `Trade`, sin heurística."""
    entry = trade.entry_order
    return {
        "entry_id": entry.exchange_order_id if entry else None,
        "symbol": trade.symbol,
        "direction": "LONG" if trade.side == SideChoices.BUY else "SHORT",
        "quantity": trade.quantity,
        "fill_price": trade.entry_price,
        "fill_time": trade.fill_time.isoformat() if trade.fill_time else None,
        "tp_price": trade.tp_price,
        "sl_price": trade.sl_price,
        "exit_price": trade.exit_price,
        "exit_reason": trade.exit_reason,
        "exit_time": trade.exit_time.isoformat() if trade.exit_time else None,
        "pnl": trade.pnl,
        "pnl_pct": trade.pnl_pct,
    }


def sync_operations_snapshot(run: "WorkflowRun", broker: "PaperBroker") -> None:
    """Refleja el estado operativo actual (pending/open/closed) en
    `WorkflowRun` (persistido, para hidratar el tab "Operations" del builder
    por REST al recargar) y lo transmite en vivo por el WS de
    `workflow_run_{id}` (`workflows/consumer.py`). Los 3 campos se
    sobreescriben completos cada vez.

    Combina AMBOS caminos de salida, cada uno con su propia fuente:
    - `order_mode="oco"` (default/legacy): heurística `_pair_entries_with_ocos`
      sobre `broker.state`, sin cambios de comportamiento.
    - `order_mode="independent"`: filas reales de `Trade`/`Order` (ver
      `workflows/models/trade.py`) -- sin heurística, el vínculo ya es
      estructural. El shape de salida (los 3 arrays JSON) es IDÉNTICO entre
      ambos caminos -- el frontend (`operations-panel.tsx`) no necesita saber
      cuál produjo cada fila.

    Llamado una vez por `dispatch_candle`, después de `broker.on_candle(...)`
    y de que los nodos de ejecución de esta pasada ya corrieron — el momento
    más actualizado posible dentro de una vela."""
    if run is None:
        return

    state = broker.state

    # Órdenes TP/SL independientes ACTIVAS -- ya no son "pendientes" en el
    # sentido de `pending_orders` (son la salida de una posición YA abierta),
    # a diferencia de las piernas OCO (`is_oco_leg`), que el filtro de abajo
    # ya excluía. Sin esto, una orden de stop independiente (is_oco_leg=False
    # por diseño, ver PositionManager) aparecería mal clasificada como
    # "pendiente" en vez de como parte de una posición abierta.
    active_exit_order_ids = set(
        Order.objects.filter(
            trade__workflow_run=run, trade__status=TradeStatus.ACTIVE,
            role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS],
        )
        .exclude(exchange_order_id=None)
        .values_list("exchange_order_id", flat=True)
    )
    pending_orders = [
        _serialize_pending_order(o) for o in state.pending_orders
        if not o.is_oco_leg and str(o.order_id) not in active_exit_order_ids
    ]

    open_positions = []
    closed_trades = []
    for entry, oco in _pair_entries_with_ocos(state):
        if oco is not None and not oco.active:
            closed_trades.append(_serialize_closed_trade(entry, oco))
        else:
            open_positions.append(_serialize_open_position(entry, oco))

    independent_trades = Trade.objects.filter(
        workflow_run=run,
        status__in=[TradeStatus.ACTIVE, TradeStatus.CLOSED_TP, TradeStatus.CLOSED_SL],
    ).prefetch_related("orders")
    for trade in independent_trades:
        if trade.status == TradeStatus.ACTIVE:
            open_positions.append(_serialize_open_trade(trade))
        else:
            closed_trades.append(_serialize_closed_trade_row(trade))

    run.pending_orders = pending_orders
    run.open_positions = open_positions
    run.closed_trades = closed_trades
    run.save(update_fields=["pending_orders", "open_positions", "closed_trades"])

    broadcast_workflow_run_event(
        run.pk,
        "workflow_operations",
        {
            "pending_orders": pending_orders,
            "open_positions": open_positions,
            "closed_trades": closed_trades,
        },
    )
