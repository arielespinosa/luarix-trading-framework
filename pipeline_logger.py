import csv
import os
from datetime import datetime, timezone
from models import Entry, StrategyContext


HEADERS = [
    "timestamp",
    "event_type",
    "candle_4h_open_time",
    "msg_transaction_time",
    "symbol",
    "side",
    "entry_label",
    "entry_status",
    "entry_price",
    "quantity",
    "tp_price",
    "sl_price",
    "client_order_id",
    "exchange_order_id",
    "oco_list_id",
    "entry_start",
    "entry_end",
]


def log_pipeline_event(
    event_type: str,
    entry: Entry,
    label: str,
    candle_4h_open_time: datetime | None = None,
    msg: dict | None = None,
    log_file: str = "logs/pipeline_events.csv",
) -> None:
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    file_exists = os.path.isfile(log_file)

    msg_transaction_time = None
    if msg and msg.get("T"):
        msg_transaction_time = datetime.fromtimestamp(msg["T"] / 1000, tz=timezone.utc)

    row = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "candle_4h_open_time": candle_4h_open_time.isoformat() if candle_4h_open_time else None,
        "msg_transaction_time": msg_transaction_time.isoformat() if msg_transaction_time else None,
        "symbol": entry.symbol,
        "side": entry.side.value if hasattr(entry.side, "value") else entry.side,
        "entry_label": label,
        "entry_status": entry.status.value if hasattr(entry.status, "value") else entry.status,
        "entry_price": entry.price,
        "quantity": entry.quantity,
        "tp_price": entry.tp_price,
        "sl_price": entry.sl_price,
        "client_order_id": entry.client_order_id,
        "exchange_order_id": entry.exchange_order_id,
        "oco_list_id": entry.oco_list_id,
        "entry_start": entry.start.isoformat() if entry.start else None,
        "entry_end": entry.end.isoformat() if entry.end else None,
    }

    with open(log_file, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=HEADERS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def get_entry_label(context: StrategyContext, entry: Entry) -> str:
    if entry is context.entry_first_30:
        return "first_30"
    if entry is context.entry_40:
        return "entry_40"
    if entry is context.entry_last_30:
        return "last_30"
    return "unknown"


def log_entries_placed(context: StrategyContext, candle_4h_open_time: datetime) -> None:
    for label, entry in [
        ("first_30", context.entry_first_30),
        ("entry_40", context.entry_40),
        ("last_30", context.entry_last_30),
    ]:
        if entry:
            log_pipeline_event("ENTRY_PLACED", entry, label, candle_4h_open_time=candle_4h_open_time)


def log_entry_filled(entry: Entry, label: str, msg: dict) -> None:
    log_pipeline_event("ENTRY_FILLED", entry, label, msg=msg)
    log_pipeline_event("TP_SL_PLACED", entry, label, msg=msg)


# ── Backtest event log (capital, P&L) ────────────────────

BT_HEADERS = [
    "timestamp", "event", "side", "price", "qty",
    "label", "tp", "sl", "capital", "pnl", "detail",
]


def log_backtest_event(
    event: str,
    candle_time: datetime,
    side: str = "",
    price: float = 0.0,
    qty: float = 0.0,
    label: str = "",
    tp: float = 0.0,
    sl: float = 0.0,
    capital: float = 0.0,
    pnl: float = 0.0,
    detail: str = "",
    log_file: str = "logs/backtest_events.csv",
) -> None:
    import os
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    exists = os.path.isfile(log_file)
    row = {
        "timestamp": candle_time.isoformat(),
        "event": event,
        "side": side,
        "price": round(price, 2),
        "qty": round(qty, 6),
        "label": label,
        "tp": round(tp, 2) if tp else 0,
        "sl": round(sl, 2) if sl else 0,
        "capital": round(capital, 2),
        "pnl": round(pnl, 2),
        "detail": detail,
    }
    with open(log_file, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=BT_HEADERS)
        if not exists:
            w.writeheader()
        w.writerow(row)


def log_backtest_summary(
    symbol: str, interval: str, total: int, n_entries: int,
    n_fills: int, n_tp: int, n_sl: int, capital_end: float,
    capital_start: float, peak: float,
    log_file: str = "logs/backtest_summary.txt",
) -> None:
    import os
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    pnl = capital_end - capital_start
    roi = pnl / capital_start * 100
    wr = n_tp / max(n_tp + n_sl, 1) * 100
    lines = [
        f"Backtest {symbol} {interval}",
        f"Velas:{total}  Entradas:{n_entries}  Fills:{n_fills}",
        f"TP:{n_tp}  SL:{n_sl}  WR:{wr:.1f}%",
        f"Capital:${capital_start:.2f}->${capital_end:.2f}  "
        f"PnL:{pnl:+.2f}({roi:+.2f}%)",
        f"Peak:${peak:.2f}",
    ]
    with open(log_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
