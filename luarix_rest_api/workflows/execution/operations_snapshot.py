from __future__ import annotations

from typing import TYPE_CHECKING

from app.brokers.paper import EngineState, PaperOCO, PaperOrder
from workflows.execution.broadcast import broadcast_workflow_run_event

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
    the same symbol."""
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


def sync_operations_snapshot(run: "WorkflowRun", broker: "PaperBroker") -> None:
    """Refleja el estado operativo actual del `PaperBroker` de esta corrida
    (pending/open/closed) en `WorkflowRun` (persistido, para hidratar el tab
    "Operations" del builder por REST al recargar) y lo transmite en vivo por
    el WS de `workflow_run_{id}` (`workflows/consumer.py`). Los 3 campos se
    sobreescriben completos cada vez — se derivan del estado COMPLETO y
    acumulado de `broker.state` (que retiene todo el historial de la
    corrida), así que no hace falta diffear contra la pasada anterior.

    Llamado una vez por `dispatch_candle`, después de `broker.on_candle(...)`
    y de que los nodos de ejecución de esta pasada ya corrieron — el momento
    más actualizado posible dentro de una vela."""
    if run is None:
        return

    state = broker.state
    pending_orders = [_serialize_pending_order(o) for o in state.pending_orders if not o.is_oco_leg]

    open_positions = []
    closed_trades = []
    for entry, oco in _pair_entries_with_ocos(state):
        if oco is not None and not oco.active:
            closed_trades.append(_serialize_closed_trade(entry, oco))
        else:
            open_positions.append(_serialize_open_position(entry, oco))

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
