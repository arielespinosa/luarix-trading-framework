import csv
import os
from datetime import datetime, timezone
from app.contexts import Entry, StrategyContext


def get_entry_label(context: StrategyContext, entry: Entry) -> str:
    if entry is context.entry_first_30:
        return "first_30"
    if entry is context.entry_40:
        return "entry_40"
    if entry is context.entry_last_30:
        return "last_30"
    return "unknown"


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
