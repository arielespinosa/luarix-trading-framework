"""
Pipeline Backtest V3
====================
Backtesting visual interactivo usando lightweight-charts.
Reproduce las velas 4h y 1d paso a paso con toda la estructura IPDA
visible en dos gráficas lado a lado.

Para ejecutar:
    python pipeline_backtest_v3.py

Para configurar: editar el objeto CONFIG justo debajo de los imports.
"""

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import pandas as pd
from lightweight_charts import Chart

from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Direction, Trend
from backtesting.chart_manager import ChartManager
from config import settings
from models import EntryStatus, StrategyContext
from strategy import initialize_ipda_target_elements
import pipeline as P

# ══════════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN — EDITAR AQUÍ
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class BacktestConfig:
    # ── Datos ────────────────────────────────────────────────────────────────
    SYMBOL:           str   = "BTCUSDT"
    START_DATE:       str   = "2024-01-01"   # desde dónde simular (YYYY-MM-DD)
    INITIAL_CAPITAL:  float = 1000.0          # USDT
    SCORE_THRESHOLD:  int   = 50              # puntuación mínima para entrar
    DATA_DIR:         str   = "backtests_data"

    # ── Reproducción ─────────────────────────────────────────────────────────
    # Milisegundos entre cada vela 4h (0 = lo más rápido posible)
    CANDLE_DELAY_MS:  int   = 80

    # ── Gráficas ─────────────────────────────────────────────────────────────
    CHART_WIDTH:      int   = 1800
    CHART_HEIGHT:     int   = 900

    # ── Exportar (mismo que V2) ───────────────────────────────────────────────
    SAVE_CSV:         bool  = True
    SAVE_JSON:        bool  = True


CONFIG = BacktestConfig()


# ══════════════════════════════════════════════════════════════════════════════
#  MultiCsvProvider  (igual que V2)
# ══════════════════════════════════════════════════════════════════════════════

class MultiCsvProvider(MarketDataProvider):
    def __init__(self, symbol: str, data_dir: str = "backtests_data"):
        self._symbol = symbol
        self._data_dir = data_dir
        self._dfs: dict[str, pd.DataFrame] = {}
        self._current_dt: pd.Timestamp | None = None
        self._load_all(symbol)

    def _load_all(self, symbol: str):
        base = Path(self._data_dir) / symbol
        if not base.exists():
            raise FileNotFoundError(f"Carpeta no encontrada: {base}")
        for csv_path in sorted(base.glob("*.csv")):
            parts = csv_path.stem.split("_")
            if len(parts) < 3:
                continue
            interval = parts[-1]
            df = pd.read_csv(csv_path, parse_dates=["date"])
            df.columns = [c.lower() for c in df.columns]
            df["date"] = pd.to_datetime(df["date"], utc=True)
            df = df.sort_values("date").reset_index(drop=True)
            self._dfs[interval] = df
        if not self._dfs:
            raise FileNotFoundError(f"No se encontraron CSVs en {base}")

    def get_raw_df(self, interval: str) -> pd.DataFrame:
        df = self._dfs.get(interval)
        if df is None:
            raise KeyError(f"Sin datos para '{interval}' ({self._symbol})")
        return df.copy()

    def set_current_time(self, dt):
        if dt is None:
            self._current_dt = None
            return
        ts = pd.Timestamp(dt) if not isinstance(dt, pd.Timestamp) else dt
        self._current_dt = ts.tz_localize("UTC") if ts.tzinfo is None else ts

    def _visible(self, interval: str) -> pd.DataFrame:
        df = self._dfs.get(interval)
        if df is None:
            for alt in ("1M", "6M", "1d"):
                if alt in self._dfs and alt != interval:
                    df = self._dfs[alt]
                    break
        if df is None:
            return pd.DataFrame()
        if self._current_dt is None:
            return df
        return df[df["date"] <= self._current_dt]

    def get_historical_candles(self, symbol, interval, start=None, end=None,
                                limit=None, format=DataFormat.OHLCV):
        df = self._visible(interval)
        if df.empty:
            if format == DataFormat.OHLCV:
                return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"])
            return []
        if start is not None:
            s = pd.Timestamp(start)
            if s.tzinfo is None:
                s = s.tz_localize("UTC")
            df = df[df["date"] >= s]
        if end is not None:
            e = pd.Timestamp(end)
            if e.tzinfo is None:
                e = e.tz_localize("UTC")
            df = df[df["date"] <= e]
        if limit is not None:
            df = df.iloc[-int(limit):]
        if format == DataFormat.OHLCV:
            cols = [c for c in ["date","open","high","low","close","volume"] if c in df.columns]
            return df[cols].copy().reset_index(drop=True)
        return [Candle(symbol, interval, open_time=r["date"], open=r["open"],
                       high=r["high"], low=r["low"], close=r["close"],
                       volume=r["volume"], is_closed=True) for _, r in df.iterrows()]

    def get_last_candles(self, symbol, interval, limit):
        return self.get_historical_candles(symbol, interval,
                                           limit=limit, format=DataFormat.CANDLE)

    def get_last_price(self, symbol):
        df = self._visible("4h")
        return float(df["close"].iloc[-1]) if not df.empty else 0.0

    def get_order_book(self, symbol, limit=20):
        return {"bids": [], "asks": []}

    def async_get_candles(self, symbol, interval, limit):
        pass


# ══════════════════════════════════════════════════════════════════════════════
#  SimBroker  (igual que V2)
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class SimOrder:
    entry_id:    str
    signal_id:   str
    slot:        str        # first_30 | mid_40 | last_30
    side:        Side
    limit_price: float
    quantity:    float
    placed_dt:   datetime
    filled:      bool  = False
    fill_price:  float = 0.0
    fill_dt:     datetime | None = None


@dataclass
class SimPosition:
    order:    SimOrder
    tp_price: float
    sl_price: float


class SimBroker:
    def __init__(self, provider: MultiCsvProvider):
        self.market_data_provider = provider
        self._oco_seq:      int  = 0
        self._order_counter: int = 0
        self.pending_orders: list[SimOrder] = []
        self._staging:       list[SimOrder] = []

    def place_order(self, req) -> tuple[OrderAck, list]:
        self._order_counter += 1
        order = SimOrder(
            entry_id=f"__staged_{self._order_counter}",
            signal_id="", slot="", side=req.side,
            limit_price=req.price, quantity=req.quantity,
            placed_dt=datetime.now(tz=timezone.utc),
        )
        self._staging.append(order)
        ack = OrderAck(
            client_order_id=req.client_order_id or f"sim-{self._order_counter}",
            symbol=req.symbol, side=req.side, status=OrderStatus.NEW,
            exchange_order_id=100000 + self._order_counter,
        )
        return ack, []

    def flush_staging(self, signal_id: str, context) -> list[SimOrder]:
        for order in self._staging:
            slot = _find_slot(context, order)
            order.entry_id  = f"{signal_id}_{slot}"
            order.signal_id = signal_id
            order.slot      = slot
            self.pending_orders.append(order)
        result = self._staging[:]
        self._staging.clear()
        return result

    def clear_staging(self):
        self._staging.clear()

    def place_oco_order(self, symbol=None, side=None, quantity=None,
                         take_profit_price=None, stop_price=None,
                         stop_limit_price=None, **kw):
        self._oco_seq += 1
        sym = symbol or settings.PIPELINE_SYMBOL
        return (
            self._oco_seq,
            OrderAck(client_order_id=f"oco-tp-{self._oco_seq}", symbol=sym,
                     side=side, status=OrderStatus.NEW,
                     exchange_order_id=200000 + self._oco_seq),
            OrderAck(client_order_id=f"oco-sl-{self._oco_seq}", symbol=sym,
                     side=side, status=OrderStatus.NEW,
                     exchange_order_id=300000 + self._oco_seq),
        )

    def update_oco(self, entry=None, new_tp=None, new_sl=None, new_sl_limit=None):
        self._oco_seq += 1
        sym = (entry.symbol if entry else None) or settings.PIPELINE_SYMBOL
        return (
            self._oco_seq,
            OrderAck(client_order_id=f"oco-tp-{self._oco_seq}", symbol=sym,
                     side=Side.SELL, status=OrderStatus.NEW,
                     exchange_order_id=200000 + self._oco_seq),
            OrderAck(client_order_id=f"oco-sl-{self._oco_seq}", symbol=sym,
                     side=Side.SELL, status=OrderStatus.NEW,
                     exchange_order_id=300000 + self._oco_seq),
        )

    def cancel_order(self, symbol=None, order_id=None):
        self.pending_orders = [o for o in self.pending_orders if o.filled]


# ══════════════════════════════════════════════════════════════════════════════
#  BacktestTracker  (igual que V2 — CSV + JSON export)
# ══════════════════════════════════════════════════════════════════════════════

SLOT_ALLOC = {"first_30": 0.30, "mid_40": 0.40, "last_30": 0.30}

_CSV_COLUMNS = [
    "signal_id","entry_id","entry_slot","symbol","side","status",
    "signal_dt","placed_dt","fill_dt","exit_dt","last_update_dt",
    "limit_price","fill_price","tp_price","sl_price","exit_price",
    "capital_at_signal","alloc_pct","quantity",
    "invested_usdt","exit_value_usdt","pnl_usdt","pnl_pct","running_capital",
    "score","score_equal","score_ob","score_divergence",
    "score_stoch","score_stoch_ob","score_bb50","score_trend",
    "trend_at_signal","equal_level","ob_top","ob_bottom","atr_at_signal",
    "signal_json_key",
]


class BacktestTracker:
    def __init__(self, symbol: str, initial_capital: float, save_csv: bool, save_json: bool):
        self.symbol   = symbol
        self.capital  = initial_capital
        self._save_csv  = save_csv
        self._save_json = save_json
        self._df    = pd.DataFrame(columns=_CSV_COLUMNS)
        self._json  = {"symbol": symbol, "signals": [], "summary": {}}
        self._sig_idx: dict[str, int] = {}
        self.n_tp   = 0
        self.n_sl   = 0

        logs = Path("logs")
        logs.mkdir(exist_ok=True)
        (logs / "plots").mkdir(exist_ok=True)
        self._csv_path  = logs / f"{symbol}.csv"
        self._json_path = logs / f"{symbol}.json"

    def _save(self):
        if self._save_csv:
            self._df.to_csv(self._csv_path, index=False)
        if self._save_json:
            with open(self._json_path, "w", encoding="utf-8") as f:
                json.dump(self._json, f, indent=2, default=str)

    def _upd(self, entry_id: str, **kw):
        mask = self._df["entry_id"] == entry_id
        kw["last_update_dt"] = _dt_str(datetime.now(tz=timezone.utc))
        for col, val in kw.items():
            self._df.loc[mask, col] = val

    def on_signal(self, signal_id, signal_dt, snapshot, context,
                  new_orders, score, structure, placed_dt):
        self._json["signals"].append(snapshot)
        self._sig_idx[signal_id] = len(self._json["signals"]) - 1

        sc_equal = 35 if structure.get("equal") else 0
        sc_ob    = 25 if structure.get("order_block") else 0
        sc_div   = 20 if structure.get("divergence") else 0
        sc_stoch = 15 if structure.get("stochastic_in_over_sell") else 0
        sc_stoch_ob = 15 if structure.get("stochastic_in_over_buy") else 0
        sc_bb50  = 15 if structure.get("bb50_entry") else 0
        trend    = context.trend
        is_buy   = context.side == Side.BUY
        sc_trend = 10 if ((is_buy and trend == Trend.BULLISH) or
                          (not is_buy and trend == Trend.BEARISH)) else 0
        equal = structure.get("equal")
        ob    = structure.get("order_block")

        for slot, entry in {"first_30": context.entry_first_30,
                             "mid_40":   context.entry_40,
                             "last_30":  context.entry_last_30}.items():
            if entry is None:
                continue
            row = {
                "signal_id": signal_id, "entry_id": f"{signal_id}_{slot}",
                "entry_slot": slot, "symbol": self.symbol,
                "side": entry.side.value if hasattr(entry.side, "value") else str(entry.side),
                "status": EntryStatus.WAITING.value,
                "signal_dt": _dt_str(signal_dt), "placed_dt": _dt_str(placed_dt),
                "fill_dt": None, "exit_dt": None,
                "last_update_dt": _dt_str(datetime.now(tz=timezone.utc)),
                "limit_price": entry.price, "fill_price": None,
                "tp_price": None, "sl_price": None, "exit_price": None,
                "capital_at_signal": round(self.capital, 4),
                "alloc_pct": SLOT_ALLOC[slot], "quantity": entry.quantity,
                "invested_usdt": None, "exit_value_usdt": None,
                "pnl_usdt": None, "pnl_pct": None, "running_capital": None,
                "score": score,
                "score_equal": sc_equal, "score_ob": sc_ob,
                "score_divergence": sc_div, "score_stoch": sc_stoch,
                "score_stoch_ob": sc_stoch_ob, "score_bb50": sc_bb50,
                "score_trend": sc_trend,
                "trend_at_signal": trend.value if trend else None,
                "equal_level": float(equal.price) if equal else None,
                "ob_top": float(ob.top) if ob else None,
                "ob_bottom": float(ob.bottom) if ob else None,
                "atr_at_signal": float(context.atr) if context.atr else None,
                "signal_json_key": signal_id,
            }
            self._df = pd.concat([self._df, pd.DataFrame([row])], ignore_index=True)
        self._save()

    def on_fill(self, entry_id, order, fill_dt, tp_price, sl_price):
        fill_value = round(order.quantity * order.fill_price, 4)
        # LONG:  pagamos fill_value  (capital -=)
        # SHORT: recibimos fill_value (capital +=)
        if order.side == Side.SELL:
            self.capital += fill_value
        else:
            self.capital -= fill_value
        self._upd(entry_id,
            status=EntryStatus.FILLED.value,
            fill_dt=_dt_str(fill_dt), fill_price=order.fill_price,
            tp_price=tp_price, sl_price=sl_price, invested_usdt=fill_value)
        sig_idx = self._sig_idx.get(order.signal_id)
        if sig_idx is not None:
            for e in self._json["signals"][sig_idx].get("entries", []):
                if e.get("slot") == order.slot:
                    e.update({"fill_price": order.fill_price, "fill_dt": _dt_str(fill_dt),
                               "tp_price": tp_price, "sl_price": sl_price, "status": "FILLED"})
                    break
        self._save()

    def on_exit(self, entry_id, signal_id, order, exit_dt, exit_price, pnl, event):
        exit_value  = order.quantity * exit_price
        # LONG:  exit_value es lo que recibimos al vender (capital +=)
        # SHORT: exit_value es lo que pagamos al recomprar (capital -=)
        if order.side == Side.SELL:
            self.capital -= exit_value
        else:
            self.capital += exit_value
        status = EntryStatus.TAKED.value if event == "tp" else EntryStatus.STOP_lOSS_BROKEN.value
        if event == "tp":
            self.n_tp += 1
        else:
            self.n_sl += 1
        self._upd(entry_id,
            status=status, exit_dt=_dt_str(exit_dt), exit_price=exit_price,
            exit_value_usdt=round(exit_value, 4),
            pnl_usdt=round(pnl, 4), pnl_pct=pnl_pct,
            running_capital=round(self.capital, 4))
        sig_idx = self._sig_idx.get(signal_id)
        if sig_idx is not None:
            json_st = "TAKED" if event == "tp" else "STOP_LOSS_BROKEN"
            for e in self._json["signals"][sig_idx].get("entries", []):
                if e.get("slot") == order.slot:
                    e.update({"status": json_st, "exit_price": exit_price,
                               "exit_dt": _dt_str(exit_dt)})
                    break
        self._save()

    def finalize(self, n_run, start_date, end_date) -> dict:
        n_fill = int(self._df["fill_dt"].notna().sum())
        pnl_total = float(self._df["pnl_usdt"].dropna().sum())
        summary = {
            "symbol": self.symbol, "start": start_date, "end": end_date,
            "candles_4h": n_run,
            "señales": len(self._json["signals"]),
            "entradas": len(self._df), "fills": n_fill,
            "tp": self.n_tp, "sl": self.n_sl,
            "win_rate_pct": round(self.n_tp / max(self.n_tp + self.n_sl, 1) * 100, 1),
            "pnl_total_usdt": round(pnl_total, 2),
            "capital_final": round(self.capital, 2),
        }
        self._json["summary"] = summary
        self._save()
        return summary


# ══════════════════════════════════════════════════════════════════════════════
#  Helpers  (igual que V2)
# ══════════════════════════════════════════════════════════════════════════════

def _dt_str(dt) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, (pd.Timestamp, datetime)):
        return str(dt)
    return str(dt)


def _find_slot(context, order: SimOrder) -> str:
    for slot, attr in [("first_30", "entry_first_30"),
                        ("mid_40",   "entry_40"),
                        ("last_30",  "entry_last_30")]:
        e = getattr(context, attr, None)
        if e and abs(e.price - order.limit_price) < 1e-6:
            return slot
    return "unknown"


def _find_entry(context, order: SimOrder):
    for attr in ("entry_first_30", "entry_40", "entry_last_30"):
        e = getattr(context, attr, None)
        if e and abs(e.price - order.limit_price) < 1e-6 and abs(e.quantity - order.quantity) < 1e-6:
            return e
    return None


def _kline_msg(dt, o, h, l, c, v, symbol: str, interval: str = "4h") -> dict:
    ts = int(dt.timestamp() * 1000) if hasattr(dt, "timestamp") else int(dt)
    interval_ms = {"4h": 4 * 3_600_000, "1d": 86_400_000}.get(interval, 4 * 3_600_000)
    return {"k": {"t": ts, "T": ts + interval_ms - 1, "s": symbol, "i": interval,
                  "f": 0, "L": 0, "o": str(o), "c": str(c), "h": str(h),
                  "l": str(l), "v": str(v), "n": 0, "x": True,
                  "q": "0", "V": "0", "Q": "0", "B": "0"}}


def _to_serializable(obj: Any) -> Any:
    if obj is None:
        return None
    if isinstance(obj, (int, float, str, bool)):
        return obj
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (datetime, pd.Timestamp)):
        return str(obj)
    if isinstance(obj, (list, tuple)):
        return [_to_serializable(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _to_serializable(v) for k, v in obj.items()}
    if hasattr(obj, "__dataclass_fields__"):
        return {k: _to_serializable(v) for k, v in vars(obj).items()}
    if hasattr(obj, "__dict__"):
        return {k: _to_serializable(v) for k, v in vars(obj).items()
                if not k.startswith("_")}
    return str(obj)


def _build_signal_snapshot(signal_id, signal_dt, score, structure, context,
                            candle_row, entry_slots) -> dict:
    equal = structure.get("equal")
    ob    = structure.get("order_block")
    div   = structure.get("divergence")
    stoch_os = structure.get("stochastic_in_over_sell", False)
    stoch_ob = structure.get("stochastic_in_over_buy", False)
    bb50  = structure.get("bb50_entry", False)
    trend = context.trend
    is_buy = context.side == Side.BUY
    return {
        "signal_id": signal_id, "signal_dt": _dt_str(signal_dt),
        "side": context.side.value if hasattr(context.side, "value") else str(context.side),
        "candle": {"open": float(candle_row["open"]), "high": float(candle_row["high"]),
                   "low": float(candle_row["low"]),   "close": float(candle_row["close"])},
        "trend": trend.value if trend else None, "score": score,
        "score_breakdown": {
            "equal_sweep":    {"active": equal is not None, "points": 35 if equal else 0,
                               "price": float(equal.price) if equal else None},
            "order_block":    {"active": ob is not None, "points": 25 if ob else 0,
                               "top": float(ob.top) if ob else None,
                               "bottom": float(ob.bottom) if ob else None},
            "stoch_divergence": {"active": div is not None, "points": 20 if div else 0},
            "stoch_oversold": {"active": bool(stoch_os), "points": 15 if stoch_os else 0},
            "stoch_overbought": {"active": bool(stoch_ob), "points": 15 if stoch_ob else 0},
            "bb50_band":      {"active": bool(bb50),  "points": 15 if bb50 else 0},
            "trend_bonus":    {"active": ((is_buy and trend == Trend.BULLISH) or
                                          (not is_buy and trend == Trend.BEARISH)),
                               "points": 10 if ((is_buy and trend == Trend.BULLISH) or
                                                 (not is_buy and trend == Trend.BEARISH)) else 0},
        },
        "market_structure": {
            "fractal":    _to_serializable(context.fractal),
            "atr":        float(context.atr) if context.atr else None,
            "annual":     {"high": context.annual_high, "low": context.annual_low},
            "semester":   {"high": context.semester_high, "low": context.semester_low},
            "equal_lows":      [_to_serializable(e) for e in context.equal_lows],
            "equal_highs":     [_to_serializable(e) for e in context.equal_highs],
            "order_blocks":    [_to_serializable(o) for o in context.order_blocks],
            "bos":             [_to_serializable(b) for b in context.bos],
            "choch":           [_to_serializable(c) for c in context.choch],
            "fair_value_gaps": [_to_serializable(f) for f in context.fair_value_gaps],
            "trend_zones":     [_to_serializable(t) for t in context.trend_zones],
        },
        "entries": [
            {"slot": slot, "limit_price": float(e.price), "quantity": float(e.quantity),
             "alloc_pct": SLOT_ALLOC.get(slot, 0), "status": e.status.value,
             "fill_price": None, "fill_dt": None, "tp_price": None,
             "sl_price": None, "exit_price": None, "exit_dt": None}
            for slot, e in entry_slots.items() if e is not None
        ],
    }


def _maybe_reset(P, broker: SimBroker, open_positions: list) -> bool:
    all_closed = all(
        e.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN)
        for e in P.context.entries
    ) if P.context.entries else False
    if P.context.amount_taked_entries >= 1 or all_closed:
        P.context.cancel_pending_entries(broker)
        P.context.reset()
        broker.pending_orders.clear()
        open_positions.clear()
        return True
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  Hilo de simulación
# ══════════════════════════════════════════════════════════════════════════════

def _print_event(tag: str, *lines: str):
    print(f"\n  [{tag}]  " + lines[0])
    for l in lines[1:]:
        print(f"          {l}")


def _simulation_thread(config: BacktestConfig, chart_mgr: ChartManager,
                       provider: MultiCsvProvider, tracker: BacktestTracker,
                       df_4h: pd.DataFrame, df_1d: pd.DataFrame,
                       start_idx_4h: int, start_idx_1d: int):
    from strategy import (calc_stop_loss, calc_strategy_score,
                          calc_take_proffit, initialize_ipda_target_elements)
    import pipeline as P

    # ── Setup pipeline ────────────────────────────────────────────────────
    sim_broker = SimBroker(provider)
    P.broker   = sim_broker
    P.context  = StrategyContext(start=df_4h["date"].iloc[0])
    P.candle_df = df_4h.iloc[:start_idx_4h].copy()
    P.start    = df_4h["date"].iloc[0]
    P.feed     = None

    provider.set_current_time(df_4h["date"].iloc[start_idx_4h - 1])
    P.context.daily_candle_df = provider.get_historical_candles(
        config.SYMBOL, interval="1d", format=DataFormat.OHLCV)
    initialize_ipda_target_elements(P.context)

    P.context.fractal = Fractal(
        high=float(df_4h["high"].iloc[:start_idx_4h].max() * 1.1),
        low=float(df_4h["low"].iloc[:start_idx_4h].min() * 0.9),
        trend=Trend.BULLISH,
        start_date=df_4h["date"].iloc[0],
    )

    # Redibujar estructura inicial en los charts (ya se hizo en initialize,
    # pero el contexto ahora está cargado correctamente con el reset del pipeline)
    chart_mgr.redraw_structure(P.context)

    open_positions: list[SimPosition] = []
    signal_counter  = 0
    last_signal_idx = -1
    stale_limit     = 180  # 4h velas ≈ 30 días
    total           = len(df_4h)
    prev_daily_dt   = P.context.last_daily_candle_datetime

    # Último timestamp diario ya añadido al chart 1d (para tracking independiente del IPDA)
    last_1d_dt_shown = (df_1d["date"].iloc[start_idx_1d - 1]
                        if start_idx_1d > 0
                        else pd.Timestamp("2000-01-01", tz="UTC"))

    for idx in range(start_idx_4h, total):
        chart_mgr.wait_for_play()
        row = df_4h.iloc[idx]
        ct  = row["date"]
        o, h, l, c, v = (float(row["open"]), float(row["high"]),
                          float(row["low"]),  float(row["close"]), float(row["volume"]))

        provider.set_current_time(ct)
        P.candle_df = pd.concat([P.candle_df, pd.DataFrame([row])], ignore_index=True)

        # ── A. Actualizar vela 4h ─────────────────────────────────────────
        chart_mgr.update_4h(row)

        # ── A2. Actualizar vela 1d cuando cambia el día ───────────────────
        # La vela 1d del día D se añade con la primera vela 4h del día D+1,
        # garantizando exactamente 1 vela diaria cada 6 velas de 4h.
        ct_day = ct.normalize()
        new_1d_rows = df_1d[
            (df_1d["date"] > last_1d_dt_shown) & (df_1d["date"] < ct_day)
        ]
        for _, drow in new_1d_rows.iterrows():
            chart_mgr.update_1d(drow)
            last_1d_dt_shown = drow["date"]

        # ── B. Fills ──────────────────────────────────────────────────────
        for order in list(sim_broker.pending_orders):
            if order.filled:
                continue
            touched = ((order.side == Side.BUY  and l <= order.limit_price) or
                       (order.side == Side.SELL and h >= order.limit_price))
            if not touched:
                continue
            order.filled   = True
            order.fill_price = (min(order.limit_price, o) if order.side == Side.BUY
                                 else max(order.limit_price, o))
            order.fill_dt  = ct

            entry = _find_entry(P.context, order)
            if entry is None:
                continue
            entry.status = EntryStatus.FILLED

            daily_df = P.context.daily_candle_df if P.context.daily_candle_df is not None else P.candle_df
            tp_price  = calc_take_proffit(entry, daily_df)
            sl_price, _ = calc_stop_loss(P.context, entry)
            entry.tp_price = tp_price
            entry.sl_price = sl_price

            open_positions.append(SimPosition(order=order, tp_price=tp_price, sl_price=sl_price))
            tracker.on_fill(order.entry_id, order, ct, tp_price, sl_price)
            chart_mgr.on_fill(order.entry_id, order.slot, order.fill_price,
                              tp_price, sl_price, ct)
            chart_mgr.update_capital(tracker.capital)

            dir_str = "LONG" if order.side == Side.BUY else "SHRT"
            _print_event(
                f"{str(ct)[:16]}  FILL {dir_str}",
                f"{order.entry_id}  fill={order.fill_price:.4f}",
                f"TP={tp_price:.4f}   SL={sl_price:.4f}   "
                f"inv=${order.fill_price * order.quantity:.2f}",
            )

        sim_broker.pending_orders = [o for o in sim_broker.pending_orders if not o.filled]

        # ── C. TP / SL ────────────────────────────────────────────────────
        for pos in list(open_positions):
            side   = pos.order.side
            tp_hit = ((side == Side.BUY  and h >= pos.tp_price) or
                      (side == Side.SELL and l <= pos.tp_price))
            sl_hit = (not tp_hit and
                      ((side == Side.BUY  and l <= pos.sl_price) or
                       (side == Side.SELL and h >= pos.sl_price)))
            if not (tp_hit or sl_hit):
                continue

            event      = "tp" if tp_hit else "sl"
            exit_price = pos.tp_price if tp_hit else pos.sl_price
            pnl        = (exit_price - pos.order.fill_price) * pos.order.quantity
            if side == Side.SELL:
                pnl = -pnl

            entry = _find_entry(P.context, pos.order)
            if entry:
                entry.status = EntryStatus.TAKED if tp_hit else EntryStatus.STOP_lOSS_BROKEN

            tracker.on_exit(pos.order.entry_id, pos.order.signal_id,
                            pos.order, ct, exit_price, pnl, event)
            if tp_hit:
                chart_mgr.on_tp_hit(pos.order.entry_id, exit_price, pnl, ct)
                tag = "✅ TP HIT"
            else:
                chart_mgr.on_sl_hit(pos.order.entry_id, exit_price, pnl, ct)
                tag = "❌ SL HIT"
            chart_mgr.update_capital(tracker.capital)

            dir_str = "LONG" if pos.order.side == Side.BUY else "SHRT"
            _print_event(
                f"{str(ct)[:16]}  {tag} {dir_str}",
                f"{pos.order.entry_id}  exit={exit_price:.4f}",
                f"PnL=${pnl:+.2f}  capital=${tracker.capital:.2f}",
            )

            open_positions.remove(pos)
            _maybe_reset(P, sim_broker, open_positions)

        # ── D. Pipeline (score → señal → entradas) ────────────────────────
        prev_n = P.context.amount_of_entries

        # Guardar daily_dt ANTES de on_4h_kline para detectar refresh de IPDA
        pre_daily_dt = P.context.last_daily_candle_datetime

        P.capital = tracker.capital
        P.on_4h_kline(_kline_msg(ct, o, h, l, c, v, config.SYMBOL, "4h"))

        # ── E. Detectar refresh de IPDA → redibujar estructura ────────────
        post_daily_dt = P.context.last_daily_candle_datetime
        if post_daily_dt != pre_daily_dt and post_daily_dt is not None:
            # Redibujar estructura en ambas gráficas (update_1d ya ocurre en A2)
            chart_mgr.redraw_structure(P.context)

        # Detectar entradas creadas por on_4h_kline.
        # NOTA: on_4h_kline refresca IPDA (context.trend se actualiza) y luego
        # calcula calc_strategy_score + create_entries si score >= 50.
        # Acá calculamos el score DESPUÉS del refresh IPDA para logging.
        if P.context.amount_of_entries > prev_n:
            tick = Candle(config.SYMBOL, "4h",
                          open_time=ct, open=o, high=h, low=l, close=c,
                          volume=v, is_closed=True)
            score, structure = calc_strategy_score(tick, P.candle_df, P.context)

            if score >= config.SCORE_THRESHOLD:
                signal_counter += 1
                signal_id       = f"{config.SYMBOL}_{signal_counter:04d}"
                last_signal_idx = idx

                new_orders = sim_broker.flush_staging(signal_id, P.context)
                entry_slots = {
                    "first_30": P.context.entry_first_30,
                    "mid_40":   P.context.entry_40,
                    "last_30":  P.context.entry_last_30,
                }
                snapshot = _build_signal_snapshot(
                    signal_id, ct, score, structure, P.context, row, entry_slots)
                tracker.on_signal(signal_id, ct, snapshot, P.context,
                                  new_orders, score, structure,
                                  placed_dt=datetime.now(tz=timezone.utc))

                # Valores para el chart
                ob  = structure.get("order_block")
                eql = structure.get("equal")
                ob_str  = f"OB [{ob.bottom:.2f}–{ob.top:.2f}]" if ob  else "—"
                eql_str = f"{eql.price:.2f}" if eql else "—"

                side_str = structure.get("side", P.context.side)
                direction = "LONG" if side_str == Side.BUY else "SHORT"

                chart_mgr.on_signal(signal_id, ct, ob, eql_str, score, entry_slots, direction=direction)

                _print_event(
                    f"{str(ct)[:16]}  SEÑAL {direction:5s} {signal_id}",
                    f"score={score}  EQL={eql_str}  {ob_str}",
                    *(f"  → {slot} @ {e.price:.4f}"
                      for slot, e in entry_slots.items() if e),
                )
            else:
                sim_broker.clear_staging()
        else:
            sim_broker.clear_staging()

        # ── F. Stale cleanup ──────────────────────────────────────────────
        if (P.context.amount_of_entries > 0 and
                P.context.amount_filled_entries == 0 and
                last_signal_idx > 0 and
                (idx - last_signal_idx) > stale_limit):
            P.context.cancel_pending_entries(sim_broker)
            P.context.reset()
            sim_broker.pending_orders.clear()
            last_signal_idx = -1
            print(f"  [STALE] Órdenes canceladas @ {str(ct)[:10]}")

        # ── G. Delay de reproducción ──────────────────────────────────────
        if config.CANDLE_DELAY_MS > 0:
            time.sleep(config.CANDLE_DELAY_MS / 1000)

        # Progreso cada 500 velas
        elapsed = idx - start_idx_4h + 1
        if elapsed % 500 == 0 or idx == total - 1:
            print(f"  [{elapsed}/{total - start_idx_4h}]  "
                  f"pending={len(sim_broker.pending_orders)}  "
                  f"pos={len(open_positions)}  "
                  f"capital=${tracker.capital:.2f}")

    # ── Fin de simulación ─────────────────────────────────────────────────
    end_date = str(df_4h["date"].iloc[-1].date())
    summary  = tracker.finalize(total - start_idx_4h,
                                str(df_4h["date"].iloc[start_idx_4h].date()),
                                end_date)
    sep = "═" * 65
    print(f"\n{sep}")
    print(f"  COMPLETADO  {config.SYMBOL}")
    print(f"  Señales:    {summary['señales']}")
    print(f"  Fills:      {summary['fills']}")
    print(f"  TP: {summary['tp']}W  |  SL: {summary['sl']}L  |  WR: {summary['win_rate_pct']}%")
    print(f"  PnL Total:  ${summary['pnl_total_usdt']:+.2f}")
    print(f"  Capital:    ${config.INITIAL_CAPITAL:.2f} → ${summary['capital_final']:.2f}")
    if config.SAVE_CSV:
        print(f"  CSV:        logs/{config.SYMBOL}.csv")
    if config.SAVE_JSON:
        print(f"  JSON:       logs/{config.SYMBOL}.json")
    print(f"{sep}")
    print("\n  Cierra la ventana del navegador para terminar.")


# ══════════════════════════════════════════════════════════════════════════════
#  Función principal
# ══════════════════════════════════════════════════════════════════════════════

def run_backtest_v3(config: BacktestConfig = CONFIG):
    sep = "═" * 65
    print(f"\n{sep}")
    print(f"  Pipeline Backtest V3  —  {config.SYMBOL}  4h + 1d")
    print(f"  Capital: ${config.INITIAL_CAPITAL:.2f}  "
          f"Score mín: {config.SCORE_THRESHOLD}  "
          f"Velocidad: {config.CANDLE_DELAY_MS}ms/vela")
    print(f"{sep}\n")

    # ── Cargar datos ──────────────────────────────────────────────────────
    provider = MultiCsvProvider(config.SYMBOL, config.DATA_DIR)
    df_4h    = provider.get_raw_df("4h")
    df_1d    = provider.get_raw_df("1d")

    start_ts = pd.Timestamp(config.START_DATE, tz="UTC")
    mask_4h  = df_4h["date"] >= start_ts
    mask_1d  = df_1d["date"] >= start_ts
    if not mask_4h.any():
        raise ValueError(f"Sin datos 4h desde {config.START_DATE}")
    if not mask_1d.any():
        raise ValueError(f"Sin datos 1d desde {config.START_DATE}")

    start_idx_4h = int(df_4h.index[mask_4h][0])
    start_idx_1d = int(df_1d.index[mask_1d][0])

    print(f"  Histórico:  {df_4h['date'].iloc[0].date()} → {df_4h['date'].iloc[start_idx_4h - 1].date()}")
    print(f"  Simulación: {df_4h['date'].iloc[start_idx_4h].date()} → {df_4h['date'].iloc[-1].date()}")
    print(f"  Velas 4h:   {len(df_4h) - start_idx_4h}\n")

    # ── IPDA inicial ──────────────────────────────────────────────────────

    provider.set_current_time(df_4h["date"].iloc[start_idx_4h - 1])
    ctx_init = StrategyContext(start=df_4h["date"].iloc[0])
    ctx_init.daily_candle_df = provider.get_historical_candles(
        config.SYMBOL, interval="1d", format=DataFormat.OHLCV)
    initialize_ipda_target_elements(ctx_init)
    ctx_init.fractal = Fractal(
        high=float(df_4h["high"].iloc[:start_idx_4h].max() * 1.1),
        low=float(df_4h["low"].iloc[:start_idx_4h].min() * 0.9),
        trend=Trend.BULLISH,
        start_date=df_4h["date"].iloc[0],
    )
    # ── Tracker ───────────────────────────────────────────────────────────
    tracker = BacktestTracker(config.SYMBOL, config.INITIAL_CAPITAL,
                              config.SAVE_CSV, config.SAVE_JSON)

    # ── Charts ────────────────────────────────────────────────────────────
    chart_mgr = ChartManager(config)
    chart_mgr.initialize(df_1d, df_4h, ctx_init, start_idx_1d, start_idx_4h)

    # ── Iniciar el webview ANTES del hilo de simulación ──────────────────
    # on_js_load() pone loaded=True antes de enviar el script inicial.
    # Si el hilo de simulación arranca antes, sus run_script() llegan al
    # webview antes que la inicialización del chart → window.{id} undefined.
    # Solución: start_display() envía el JS inicial (non-blocking) y luego
    # arrancamos el hilo de simulación (ya es seguro).
    chart_mgr.start_display()

    # ── Hilo de simulación ────────────────────────────────────────────────
    t = threading.Thread(
        target=_simulation_thread,
        args=(config, chart_mgr, provider, tracker,
              df_4h, df_1d, start_idx_4h, start_idx_1d),
        daemon=True,
    )
    t.start()

    # Bloquear el hilo principal en el event loop del chart
    chart_mgr.run_event_loop()


# ══════════════════════════════════════════════════════════════════════════════
#  Entry point
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    run_backtest_v3(CONFIG)
