"""
Pipeline Backtest V2
====================
Backtesting del pipeline sobre velas 4h con:
  - CSV rico (pandas) actualizado in-place por evento — una fila por Entry
  - JSON por activo con snapshot completo de estructura de mercado por señal
  - Función plot_market_structure(json_path) que guarda PNGs en logs/plots/

Uso:
    python pipeline_backtest_v2.py --symbol BTCUSDT --start 2024-01-01
    python pipeline_backtest_v2.py --symbol ETHUSDT --start 2023-01-01 --capital 5000 --plot
    python pipeline_backtest_v2.py --symbol BTCUSDT --start 2024-01-01 --threshold 20 --plot
"""

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import Rectangle

from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Trend
from config import settings
from models import EntryStatus, StrategyContext


# ── MultiCsvProvider ──────────────────────────────────────────────────────────

class MultiCsvProvider(MarketDataProvider):
    """
    Sirve datos OHLCV desde CSVs locales (backtests_data/{SYMBOL}/).
    Usa set_current_time() para simular visibilidad incremental (sin look-ahead).
    """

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
            interval = parts[-1]  # e.g. "4h", "1d", "1M", "6M"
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
            raise KeyError(f"Sin datos para intervalo '{interval}' ({self._symbol})")
        return df.copy()

    def set_current_time(self, dt):
        if dt is None:
            self._current_dt = None
            return
        ts = pd.Timestamp(dt) if not isinstance(dt, pd.Timestamp) else dt
        self._current_dt = ts.tz_localize("UTC") if ts.tzinfo is None else ts

    def _visible(self, interval: str) -> pd.DataFrame:
        # Intenta intervalo exacto, luego fallback "6M" → "1M" etc.
        df = self._dfs.get(interval)
        if df is None:
            # Fallback: monthly para "6M" y "12M"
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
            start_ts = pd.Timestamp(start)
            if start_ts.tzinfo is None:
                start_ts = start_ts.tz_localize("UTC")
            df = df[df["date"] >= start_ts]
        if end is not None:
            end_ts = pd.Timestamp(end)
            if end_ts.tzinfo is None:
                end_ts = end_ts.tz_localize("UTC")
            df = df[df["date"] <= end_ts]
        if limit is not None:
            df = df.iloc[-int(limit):]
        if format == DataFormat.OHLCV:
            cols = [c for c in ["date", "open", "high", "low", "close", "volume"] if c in df.columns]
            return df[cols].copy()
        return [
            Candle(symbol, interval,
                   open_time=row["date"], open=row["open"],
                   high=row["high"], low=row["low"], close=row["close"],
                   volume=row["volume"], is_closed=True)
            for _, row in df.iterrows()
        ]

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


# ── SimOrder & SimPosition ────────────────────────────────────────────────────

@dataclass
class SimOrder:
    entry_id: str
    signal_id: str
    slot: str           # first_30 | mid_40 | last_30
    side: Side
    limit_price: float
    quantity: float
    placed_dt: datetime
    filled: bool = False
    fill_price: float = 0.0
    fill_dt: datetime | None = None


@dataclass
class SimPosition:
    order: SimOrder
    tp_price: float
    sl_price: float


# ── SimBroker ─────────────────────────────────────────────────────────────────

class SimBroker:
    """Simula el exchange sin efectos secundarios. Estado gestionado externamente."""

    def __init__(self, provider: MultiCsvProvider):
        self.market_data_provider = provider
        self._oco_seq: int = 0
        self._order_counter: int = 0
        self.pending_orders: list[SimOrder] = []
        self._staging: list[SimOrder] = []  # buffer de place_order hasta flush_staging

    def place_order(self, req) -> tuple[OrderAck, list]:
        self._order_counter += 1
        order = SimOrder(
            entry_id=f"__staged_{self._order_counter}",
            signal_id="",
            slot="",
            side=req.side,
            limit_price=req.price,
            quantity=req.quantity,
            placed_dt=datetime.now(tz=timezone.utc),
        )
        self._staging.append(order)
        ack = OrderAck(
            client_order_id=req.client_order_id or f"sim-{self._order_counter}",
            symbol=req.symbol,
            side=req.side,
            status=OrderStatus.NEW,
            exchange_order_id=100000 + self._order_counter,
        )
        return ack, []

    def flush_staging(self, signal_id: str, context) -> list[SimOrder]:
        """Asigna IDs definitivos y mueve staged → pending_orders."""
        for order in self._staging:
            slot = _find_slot(context, order)
            order.entry_id = f"{signal_id}_{slot}"
            order.signal_id = signal_id
            order.slot = slot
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


# ── BacktestTracker ────────────────────────────────────────────────────────────

SLOT_ALLOC = {"first_30": 0.30, "mid_40": 0.40, "last_30": 0.30}

_CSV_COLUMNS = [
    "signal_id", "entry_id", "entry_slot", "symbol", "side", "status",
    "signal_dt", "placed_dt", "fill_dt", "exit_dt", "last_update_dt",
    "limit_price", "fill_price", "tp_price", "sl_price", "exit_price",
    "capital_at_signal", "alloc_pct", "quantity",
    "invested_usdt", "exit_value_usdt", "pnl_usdt", "pnl_pct", "running_capital",
    "score", "score_equal", "score_ob", "score_divergence",
    "score_stoch", "score_bb50", "score_trend",
    "trend_at_signal", "equal_level", "ob_top", "ob_bottom", "atr_at_signal",
    "signal_json_key",
]


class BacktestTracker:
    """Gestiona el DataFrame de resultados (CSV) y el JSON de estructura de mercado."""

    def __init__(self, symbol: str, initial_capital: float):
        self.symbol = symbol
        self.capital = initial_capital
        self._df = pd.DataFrame(columns=_CSV_COLUMNS)
        self._json: dict = {"symbol": symbol, "signals": [], "summary": {}}
        self._sig_idx: dict[str, int] = {}  # signal_id → índice en _json["signals"]

        logs = Path("logs")
        logs.mkdir(exist_ok=True)
        (logs / "plots").mkdir(exist_ok=True)
        self._csv_path = logs / f"{symbol}.csv"
        self._json_path = logs / f"{symbol}.json"

    def _save(self):
        self._df.to_csv(self._csv_path, index=False)
        with open(self._json_path, "w", encoding="utf-8") as f:
            json.dump(self._json, f, indent=2, default=str)

    def _update_row(self, entry_id: str, **kwargs):
        """Actualiza campos de una fila existente in-place."""
        mask = self._df["entry_id"] == entry_id
        kwargs["last_update_dt"] = _dt_str(datetime.now(tz=timezone.utc))
        for col, val in kwargs.items():
            self._df.loc[mask, col] = val

    # ── Eventos ───────────────────────────────────────────────────────────────

    def on_signal(self, signal_id: str, signal_dt, snapshot: dict,
                  context, new_orders: list[SimOrder],
                  score: int, structure: dict, placed_dt: datetime):
        """Registra una señal: añade filas al CSV y snapshot al JSON."""
        self._json["signals"].append(snapshot)
        self._sig_idx[signal_id] = len(self._json["signals"]) - 1

        sc_equal = 35 if structure.get("equal") else 0
        sc_ob    = 25 if structure.get("order_block") else 0
        sc_div   = 20 if structure.get("divergence") else 0
        sc_stoch = 10 if structure.get("stochastic_in_over_sell") else 0
        sc_bb50  = 15 if structure.get("bb50_entry") else 0
        trend    = context.trend
        sc_trend = 10 if trend == Trend.BULLISH else 0

        equal = structure.get("equal")
        ob    = structure.get("order_block")

        slot_entries = {
            "first_30": context.entry_first_30,
            "mid_40":   context.entry_40,
            "last_30":  context.entry_last_30,
        }

        for slot, entry in slot_entries.items():
            if entry is None:
                continue
            entry_id = f"{signal_id}_{slot}"
            row = {
                "signal_id": signal_id,
                "entry_id": entry_id,
                "entry_slot": slot,
                "symbol": self.symbol,
                "side": entry.side.value if hasattr(entry.side, "value") else str(entry.side),
                "status": EntryStatus.WAITING.value,
                "signal_dt": _dt_str(signal_dt),
                "placed_dt": _dt_str(placed_dt),
                "fill_dt": None, "exit_dt": None,
                "last_update_dt": _dt_str(datetime.now(tz=timezone.utc)),
                "limit_price": entry.price,
                "fill_price": None, "tp_price": None, "sl_price": None, "exit_price": None,
                "capital_at_signal": round(self.capital, 4),
                "alloc_pct": SLOT_ALLOC[slot],
                "quantity": entry.quantity,
                "invested_usdt": None, "exit_value_usdt": None,
                "pnl_usdt": None, "pnl_pct": None, "running_capital": None,
                "score": score,
                "score_equal": sc_equal, "score_ob": sc_ob,
                "score_divergence": sc_div, "score_stoch": sc_stoch,
                "score_bb50": sc_bb50, "score_trend": sc_trend,
                "trend_at_signal": trend.value if trend else None,
                "equal_level": float(equal.price) if equal else None,
                "ob_top": float(ob.top) if ob else None,
                "ob_bottom": float(ob.bottom) if ob else None,
                "atr_at_signal": float(context.atr) if context.atr else None,
                "signal_json_key": signal_id,
            }
            self._df = pd.concat([self._df, pd.DataFrame([row])], ignore_index=True)

        ob_str = f"  OB=[{ob.bottom:.2f}–{ob.top:.2f}]" if ob else ""
        eq_str = f"  EQL={equal.price:.2f}" if equal else ""
        print(f"  [SEÑAL] {signal_id} @ {_dt_str(signal_dt)[:16]}  "
              f"score={score}{eq_str}{ob_str}")
        self._save()

    def on_fill(self, entry_id: str, order: SimOrder,
                fill_dt, tp_price: float, sl_price: float):
        """Actualiza la fila del fill in-place en el CSV y en el JSON."""
        invested = round(order.quantity * order.fill_price, 4)
        self.capital -= invested

        self._update_row(entry_id,
            status=EntryStatus.FILLED.value,
            fill_dt=_dt_str(fill_dt),
            fill_price=order.fill_price,
            tp_price=tp_price,
            sl_price=sl_price,
            invested_usdt=invested,
        )

        # Actualizar entrada en JSON
        sig_idx = self._sig_idx.get(order.signal_id)
        if sig_idx is not None:
            for e in self._json["signals"][sig_idx].get("entries", []):
                if e.get("slot") == order.slot:
                    e.update({"fill_price": order.fill_price,
                               "fill_dt": _dt_str(fill_dt),
                               "tp_price": tp_price,
                               "sl_price": sl_price,
                               "status": "FILLED"})
                    break

        print(f"  [FILL]  {entry_id} @ {order.fill_price:.4f} "
              f" TP={tp_price:.4f}  SL={sl_price:.4f}  inv=${invested:.2f}")
        self._save()

    def on_exit(self, entry_id: str, signal_id: str, order: SimOrder,
                exit_dt, exit_price: float, pnl: float, event: str):
        """Actualiza la fila de la salida (TP o SL) in-place."""
        invested    = order.quantity * order.fill_price
        exit_value  = order.quantity * exit_price
        pnl_pct     = round(pnl / invested * 100, 4) if invested > 0 else 0.0
        self.capital += exit_value
        status = EntryStatus.TAKED.value if event == "tp" else EntryStatus.STOP_lOSS_BROKEN.value

        self._update_row(entry_id,
            status=status,
            exit_dt=_dt_str(exit_dt),
            exit_price=exit_price,
            exit_value_usdt=round(exit_value, 4),
            pnl_usdt=round(pnl, 4),
            pnl_pct=pnl_pct,
            running_capital=round(self.capital, 4),
        )

        # Actualizar entrada en JSON
        sig_idx = self._sig_idx.get(signal_id)
        if sig_idx is not None:
            json_status = "TAKED" if event == "tp" else "STOP_LOSS_BROKEN"
            for e in self._json["signals"][sig_idx].get("entries", []):
                if e.get("slot") == order.slot:
                    e.update({"status": json_status,
                               "exit_price": exit_price,
                               "exit_dt": _dt_str(exit_dt)})
                    break

        tag = "✅ TP" if event == "tp" else "❌ SL"
        print(f"  [{tag}]   {entry_id} @ {exit_price:.4f} "
              f" PnL=${pnl:+.2f} ({pnl_pct:+.2f}%)  capital=${self.capital:.2f}")
        self._save()

    def finalize(self, n_run: int, start_date: str, end_date: str) -> dict:
        n_tp = int((self._df["status"] == EntryStatus.TAKED.value).sum())
        n_sl = int((self._df["status"] == EntryStatus.STOP_lOSS_BROKEN.value).sum())
        n_fill = int((self._df["fill_dt"].notna()).sum())
        pnl_total = float(self._df["pnl_usdt"].dropna().sum())

        summary = {
            "symbol": self.symbol,
            "start": start_date,
            "end": end_date,
            "candles_4h_simulados": n_run,
            "total_señales": len(self._json["signals"]),
            "total_entradas": len(self._df),
            "fills": n_fill,
            "tp": n_tp,
            "sl": n_sl,
            "win_rate_pct": round(n_tp / max(n_tp + n_sl, 1) * 100, 1),
            "pnl_total_usdt": round(pnl_total, 2),
            "capital_final": round(self.capital, 2),
        }
        self._json["summary"] = summary
        self._save()
        return summary


# ── Helpers ───────────────────────────────────────────────────────────────────

def _dt_str(dt) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, pd.Timestamp):
        return dt.isoformat()
    if isinstance(dt, datetime):
        return dt.isoformat()
    return str(dt)


def _find_slot(context, order: SimOrder) -> str:
    e1 = context.entry_first_30
    e2 = context.entry_40
    e3 = context.entry_last_30
    if e1 and abs(e1.price - order.limit_price) < 1e-6:
        return "first_30"
    if e2 and abs(e2.price - order.limit_price) < 1e-6:
        return "mid_40"
    if e3 and abs(e3.price - order.limit_price) < 1e-6:
        return "last_30"
    return "unknown"


def _find_entry(context, order: SimOrder):
    """Devuelve el Entry del contexto que corresponde a una SimOrder."""
    for attr in ("entry_first_30", "entry_40", "entry_last_30"):
        e = getattr(context, attr, None)
        if e and abs(e.price - order.limit_price) < 1e-6 and abs(e.quantity - order.quantity) < 1e-6:
            return e
    return None


def _kline_msg(dt, o, h, l, c, v, symbol: str, interval: str = "4h") -> dict:
    ts = int(dt.timestamp() * 1000) if hasattr(dt, "timestamp") else int(dt)
    interval_ms = {"4h": 4 * 3_600_000, "1d": 86_400_000}.get(interval, 4 * 3_600_000)
    return {
        "k": {
            "t": ts, "T": ts + interval_ms - 1, "s": symbol, "i": interval,
            "f": 0, "L": 0,
            "o": str(o), "c": str(c), "h": str(h), "l": str(l), "v": str(v),
            "n": 0, "x": True, "q": "0", "V": "0", "Q": "0", "B": "0",
        }
    }


def _to_serializable(obj: Any) -> Any:
    """Convierte tipos personalizados (dataclasses, enums, datetimes) a JSON-safe."""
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


def _build_signal_snapshot(signal_id: str, signal_dt, score: int,
                            structure: dict, context, candle_row,
                            entry_slots: dict) -> dict:
    """Serializa el snapshot completo de señal + estructura de mercado."""
    equal     = structure.get("equal")
    ob        = structure.get("order_block")
    divergence = structure.get("divergence")
    stoch_os  = structure.get("stochastic_in_over_sell", False)
    bb50      = structure.get("bb50_entry", False)
    trend     = context.trend

    return {
        "signal_id": signal_id,
        "signal_dt": _dt_str(signal_dt),
        "candle": {
            "open": float(candle_row["open"]),
            "high": float(candle_row["high"]),
            "low":  float(candle_row["low"]),
            "close": float(candle_row["close"]),
        },
        "trend": trend.value if trend else None,
        "score": score,
        "score_breakdown": {
            "equal_sweep":    {"active": equal is not None,   "points": 35 if equal else 0,
                               "price": float(equal.price) if equal else None},
            "order_block":    {"active": ob is not None,      "points": 25 if ob else 0,
                               "top": float(ob.top) if ob else None,
                               "bottom": float(ob.bottom) if ob else None,
                               "mitigated": bool(ob.mitigated) if ob else None},
            "stoch_divergence": {"active": divergence is not None, "points": 20 if divergence else 0,
                                 "direction": divergence.value if isinstance(divergence, Enum) else str(divergence) if divergence else None},
            "stoch_oversold": {"active": bool(stoch_os),    "points": 10 if stoch_os else 0},
            "bb50_band":      {"active": bool(bb50),         "points": 15 if bb50 else 0},
            "trend_bonus":    {"active": trend == Trend.BULLISH, "points": 10 if trend == Trend.BULLISH else 0},
        },
        "market_structure": {
            "fractal":    _to_serializable(context.fractal),
            "atr":        float(context.atr) if context.atr else None,
            "annual":     {"high": context.annual_high, "low": context.annual_low},
            "semester":   {"high": context.semester_high, "low": context.semester_low},
            "equal_lows":     [_to_serializable(e) for e in context.equal_lows],
            "equal_highs":    [_to_serializable(e) for e in context.equal_highs],
            "order_blocks":   [_to_serializable(o) for o in context.order_blocks],
            "bos":            [_to_serializable(b) for b in context.bos],
            "choch":          [_to_serializable(c) for c in context.choch],
            "fair_value_gaps":[_to_serializable(f) for f in context.fair_value_gaps],
            "trend_zones":    [_to_serializable(t) for t in context.trend_zones],
        },
        "entries": [
            {
                "slot": slot,
                "limit_price": float(e.price),
                "quantity": float(e.quantity),
                "alloc_pct": SLOT_ALLOC.get(slot, 0),
                "fill_price": None, "fill_dt": None,
                "tp_price": None, "sl_price": None,
                "status": e.status.value,
                "exit_price": None, "exit_dt": None,
            }
            for slot, e in entry_slots.items() if e is not None
        ],
    }


def _maybe_reset(P, broker: SimBroker, open_positions: list) -> bool:
    """Resetea el contexto si el ciclo de trading terminó."""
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


# ── run_backtest ──────────────────────────────────────────────────────────────

def run_backtest(symbol: str, start_date: str,
                 initial_capital: float = 1000.0,
                 score_threshold: int = 50,
                 data_dir: str = "backtests_data") -> dict:
    """
    Ejecuta el backtest desde start_date hasta el final de los datos disponibles.

    Args:
        symbol:           Símbolo, ej. "BTCUSDT"
        start_date:       Fecha de inicio "YYYY-MM-DD"
        initial_capital:  Capital inicial en USDT
        score_threshold:  Puntuación mínima para abrir entradas (default 50)
        data_dir:         Carpeta raíz con los datos históricos
    """
    from strategy import (calc_stop_loss, calc_strategy_score, calc_take_proffit,
                          initialize_ipda_target_elements)
    import pipeline as P

    sep = "=" * 65
    print(f"\n{sep}")
    print(f"  Pipeline Backtest V2  —  {symbol}  4h")
    print(f"  Capital inicial: ${initial_capital:.2f}  |  Score mínimo: {score_threshold}")
    print(f"{sep}")

    # ── 1. Cargar datos ───────────────────────────────────────────────────────
    provider = MultiCsvProvider(symbol, data_dir)
    df_4h = provider.get_raw_df("4h")

    start_ts = pd.Timestamp(start_date, tz="UTC")
    start_mask = df_4h["date"] >= start_ts
    if not start_mask.any():
        raise ValueError(f"Sin datos desde {start_date} para {symbol}")
    start_idx = int(df_4h.index[start_mask][0])

    print(f"  Histórico IPDA: {df_4h['date'].iloc[0].date()} → "
          f"{df_4h['date'].iloc[start_idx - 1].date()}")
    print(f"  Simulación:     {df_4h['date'].iloc[start_idx].date()} → "
          f"{df_4h['date'].iloc[-1].date()}")
    print(f"  Velas 4h simuladas: {len(df_4h) - start_idx}\n")

    # ── 2. Inicializar pipeline (monkey-patch) ────────────────────────────────
    sim_broker = SimBroker(provider)
    P.broker = sim_broker
    P.context = StrategyContext(start=df_4h["date"].iloc[0])
    P.candle_df = df_4h.iloc[:start_idx].copy()
    # P.start se usa en pipeline.py para filtrar get_historical_candles en IPDA refresh
    P.start = df_4h["date"].iloc[0]
    P.feed = None

    # IPDA inicial con todos los datos históricos hasta start_date
    provider.set_current_time(df_4h["date"].iloc[start_idx - 1])
    P.context.daily_candle_df = provider.get_historical_candles(
        symbol, interval="1d", format=DataFormat.OHLCV
    )
    initialize_ipda_target_elements(P.context)

    P.context.fractal = Fractal(
        high=float(df_4h["high"].iloc[:start_idx].max() * 1.1),
        low=float(df_4h["low"].iloc[:start_idx].min() * 0.9),
        trend=Trend.BULLISH,
        start_date=df_4h["date"].iloc[0],
    )

    # ── 3. Estado del backtest ────────────────────────────────────────────────
    tracker = BacktestTracker(symbol, initial_capital)
    open_positions: list[SimPosition] = []
    signal_counter = 0
    last_signal_idx = -1
    stale_limit = 180  # 180 velas 4h ≈ 30 días sin fill → cancelar

    total = len(df_4h)

    for idx in range(start_idx, total):
        row = df_4h.iloc[idx]
        ct  = row["date"]
        o, h, l, c, v = (float(row["open"]), float(row["high"]),
                          float(row["low"]),  float(row["close"]), float(row["volume"]))

        provider.set_current_time(ct)

        # Añadir vela actual a candle_df (para indicadores como stoch/bb50)
        P.candle_df = pd.concat([P.candle_df, pd.DataFrame([row])], ignore_index=True)

        # ── A. Simular fills de órdenes limit ─────────────────────────────
        for order in list(sim_broker.pending_orders):
            if order.filled:
                continue
            touched = (order.side == Side.BUY and l <= order.limit_price) or \
                      (order.side == Side.SELL and h >= order.limit_price)
            if not touched:
                continue

            order.filled = True
            order.fill_price = (min(order.limit_price, o) if order.side == Side.BUY
                                 else max(order.limit_price, o))
            order.fill_dt = ct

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

        # Limpiar órdenes ya llenadas de la lista de pendientes
        sim_broker.pending_orders = [o for o in sim_broker.pending_orders if not o.filled]

        # ── B. Simular TP / SL ────────────────────────────────────────────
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

            tracker.on_exit(pos.order.entry_id, pos.order.signal_id, pos.order,
                            ct, exit_price, pnl, event)
            open_positions.remove(pos)
            _maybe_reset(P, sim_broker, open_positions)

        # ── C. Ejecutar pipeline (score → señal → entradas) ────────────────
        prev_n = P.context.amount_of_entries

        # Pre-capturar score ANTES de on_4h_kline para logging de señal
        pre_score_data = None
        if prev_n == 0:
            try:
                tick = Candle(symbol, "4h",
                              open_time=ct, open=o, high=h, low=l, close=c,
                              volume=v, is_closed=True)
                s, struct = calc_strategy_score(tick, P.candle_df, P.context)
                pre_score_data = (s, struct, tick)
            except Exception as ex:
                pre_score_data = None

        P.on_4h_kline(_kline_msg(ct, o, h, l, c, v, symbol=symbol, interval="4h"))

        # Detectar si on_4h_kline creó nuevas entradas
        if P.context.amount_of_entries > prev_n and pre_score_data:
            score, structure, tick = pre_score_data
            if score > score_threshold:
                signal_counter += 1
                signal_id = f"{symbol}_{signal_counter:04d}"
                last_signal_idx = idx

                new_orders = sim_broker.flush_staging(signal_id, P.context)

                entry_slots = {
                    "first_30": P.context.entry_first_30,
                    "mid_40":   P.context.entry_40,
                    "last_30":  P.context.entry_last_30,
                }
                snapshot = _build_signal_snapshot(
                    signal_id, ct, score, structure,
                    P.context, row, entry_slots
                )
                tracker.on_signal(
                    signal_id, ct, snapshot, P.context,
                    new_orders, score, structure,
                    placed_dt=datetime.now(tz=timezone.utc)
                )
            else:
                sim_broker.clear_staging()
        else:
            sim_broker.clear_staging()

        # ── D. Stale cleanup: cancelar si llevan demasiado sin fill ───────
        if (P.context.amount_of_entries > 0 and
                P.context.amount_filled_entries == 0 and
                last_signal_idx > 0 and
                (idx - last_signal_idx) > stale_limit):
            P.context.cancel_pending_entries(sim_broker)
            P.context.reset()
            sim_broker.pending_orders.clear()
            last_signal_idx = -1
            print(f"  [STALE] Órdenes canceladas por inactividad @ {ct.date()}")

        # Progreso
        elapsed = idx - start_idx + 1
        if elapsed % 500 == 0 or idx == total - 1:
            print(f"  [{elapsed}/{total - start_idx}]  "
                  f"pending={len(sim_broker.pending_orders)}  "
                  f"posiciones={len(open_positions)}  "
                  f"capital=${tracker.capital:.2f}")

    # ── Resultados ─────────────────────────────────────────────────────────
    end_date = str(df_4h["date"].iloc[-1].date())
    summary = tracker.finalize(total - start_idx, start_date, end_date)

    print(f"\n{sep}")
    print(f"  COMPLETADO  {symbol}")
    print(f"  Señales:    {summary['total_señales']}")
    print(f"  Entradas:   {summary['total_entradas']}")
    print(f"  Fills:      {summary['fills']}")
    print(f"  TP: {summary['tp']}W  |  SL: {summary['sl']}L  |  WR: {summary['win_rate_pct']}%")
    print(f"  PnL Total:  ${summary['pnl_total_usdt']:+.2f}")
    print(f"  Capital:    ${initial_capital:.2f} → ${summary['capital_final']:.2f}")
    print(f"  CSV:        logs/{symbol}.csv")
    print(f"  JSON:       logs/{symbol}.json")
    print(f"{sep}\n")
    return summary


# ── plot_market_structure ──────────────────────────────────────────────────────

def _load_4h_df(symbol: str, data_dir: str = "backtests_data") -> pd.DataFrame:
    base = Path(data_dir) / symbol
    for csv_path in base.glob("*_4h.csv"):
        df = pd.read_csv(csv_path, parse_dates=["date"])
        df.columns = [c.lower() for c in df.columns]
        df["date"] = pd.to_datetime(df["date"], utc=True)
        return df.sort_values("date").reset_index(drop=True)
    raise FileNotFoundError(f"No se encontró CSV 4h para {symbol} en {base}")


def _draw_candles(ax, df: pd.DataFrame):
    """Dibuja velas OHLCV con matplotlib puro."""
    width = 0.6
    for i, (_, row) in enumerate(df.iterrows()):
        o, h, l, c = row["open"], row["high"], row["low"], row["close"]
        color = "#26a69a" if c >= o else "#ef5350"
        ax.plot([i, i], [l, h], color=color, linewidth=0.8, zorder=2)
        rect = Rectangle((i - width / 2, min(o, c)), width, abs(c - o),
                          facecolor=color, edgecolor=color, linewidth=0.4, zorder=3)
        ax.add_patch(rect)


def _save_plot(symbol: str, signal: dict, entry: dict,
               df_4h: pd.DataFrame, event: str, plots_dir: Path,
               window_before: int = 40):
    """
    Genera y guarda un PNG para un evento de entrada (entry / tp / sl).

    Nombre:  {SYMBOL}_{signal_id}_{slot}_{event}_{YYYYMMDD}.png
    """
    ms = signal["market_structure"]
    signal_dt = pd.Timestamp(signal["signal_dt"]).tz_convert("UTC")

    # Índice de la señal en df_4h
    sig_idx = int((df_4h["date"] - signal_dt).abs().idxmin())

    # Índice del evento
    if event == "entry" and entry.get("fill_dt"):
        event_dt = pd.Timestamp(entry["fill_dt"]).tz_convert("UTC")
    elif event in ("tp", "sl") and entry.get("exit_dt"):
        event_dt = pd.Timestamp(entry["exit_dt"]).tz_convert("UTC")
    else:
        # Si no hay fecha de evento, mostrar ventana fija desde la señal
        event_dt = signal_dt + pd.Timedelta(hours=40 * 4)

    evt_idx = int((df_4h["date"] - event_dt).abs().idxmin())

    win_start = max(0, sig_idx - window_before)
    win_end   = min(len(df_4h) - 1, evt_idx + 10)
    df_win = df_4h.iloc[win_start:win_end + 1].copy().reset_index(drop=True)
    if df_win.empty:
        return

    n       = len(df_win)
    sig_pos = sig_idx - win_start
    evt_pos = evt_idx - win_start
    pr_range = df_win["high"].max() - df_win["low"].min()
    offset   = pr_range * 0.015

    # ── Figura ────────────────────────────────────────────────────────────
    fig, ax = plt.subplots(figsize=(18, 8))
    ax.set_facecolor("#131722")
    fig.patch.set_facecolor("#131722")

    _draw_candles(ax, df_win)

    # ── Equal Lows / Highs ────────────────────────────────────────────────
    for eql in ms.get("equal_lows", []):
        price = eql.get("price") if isinstance(eql, dict) else None
        if price:
            ax.axhline(price, color="#2196F3", lw=0.9, ls="--", alpha=0.85, zorder=4)
            ax.text(n - 0.5, price, f" EQL {price:.2f}", color="#2196F3",
                    fontsize=6.5, va="bottom", ha="right", zorder=5)

    for eqh in ms.get("equal_highs", []):
        price = eqh.get("price") if isinstance(eqh, dict) else None
        if price:
            ax.axhline(price, color="#FF9800", lw=0.9, ls="--", alpha=0.85, zorder=4)
            ax.text(n - 0.5, price, f" EQH {price:.2f}", color="#FF9800",
                    fontsize=6.5, va="top", ha="right", zorder=5)

    # ── Order Blocks ──────────────────────────────────────────────────────
    for ob in ms.get("order_blocks", []):
        if not isinstance(ob, dict):
            continue
        top, bottom = ob.get("top"), ob.get("bottom")
        if top and bottom:
            rect = Rectangle((0, bottom), n, top - bottom,
                              facecolor="#4CAF50", edgecolor="#4CAF50",
                              alpha=0.10, lw=0.8, zorder=1)
            ax.add_patch(rect)
            ax.text(0.5, (top + bottom) / 2, "OB", color="#4CAF50",
                    fontsize=7, va="center", zorder=5)

    # ── Fair Value Gaps ───────────────────────────────────────────────────
    for fvg in ms.get("fair_value_gaps", []):
        if not isinstance(fvg, dict):
            continue
        top, bottom = fvg.get("top"), fvg.get("bottom")
        if top and bottom:
            rect = Rectangle((0, bottom), n, top - bottom,
                              facecolor="#FFC107", alpha=0.08, lw=0, zorder=1)
            ax.add_patch(rect)

    # ── BOS / CHOCH ───────────────────────────────────────────────────────
    for bos in ms.get("bos", []):
        price = (bos.get("level") or bos.get("price") or bos.get("broke_at")) if isinstance(bos, dict) else None
        if price:
            ax.axhline(price, color="#FF9800", lw=0.6, ls=":", alpha=0.65, zorder=4)
            ax.text(0.5, price, "BOS", color="#FF9800", fontsize=6, va="bottom", zorder=5)

    for choch in ms.get("choch", []):
        price = (choch.get("level") or choch.get("price") or choch.get("broke_at")) if isinstance(choch, dict) else None
        if price:
            ax.axhline(price, color="#9C27B0", lw=0.6, ls=":", alpha=0.65, zorder=4)
            ax.text(0.5, price, "CHOCH", color="#9C27B0", fontsize=6, va="bottom", zorder=5)

    # ── Líneas de entrada / TP / SL ───────────────────────────────────────
    limit_price = entry.get("limit_price")
    if limit_price:
        ax.axhline(limit_price, color="#64B5F6", lw=1.2, ls="-", alpha=0.9, zorder=4)
        ax.text(n - 0.5, limit_price, f" LIM {limit_price:.4f}",
                color="#64B5F6", fontsize=7, va="top", ha="right", zorder=5)

    tp = entry.get("tp_price")
    if tp:
        ax.axhline(tp, color="#4CAF50", lw=1.0, ls="--", alpha=0.9, zorder=4)
        ax.text(n - 0.5, tp, f" TP {tp:.4f}",
                color="#4CAF50", fontsize=7, va="bottom", ha="right", zorder=5)

    sl = entry.get("sl_price")
    if sl:
        ax.axhline(sl, color="#F44336", lw=1.0, ls="--", alpha=0.9, zorder=4)
        ax.text(n - 0.5, sl, f" SL {sl:.4f}",
                color="#F44336", fontsize=7, va="top", ha="right", zorder=5)

    # ── Marcadores de evento ──────────────────────────────────────────────
    # Señal (flecha azul abajo)
    if 0 <= sig_pos < n:
        y_sig = df_win.iloc[sig_pos]["low"] - offset
        ax.annotate("▼ SIG", xy=(sig_pos, y_sig), color="#2196F3",
                    fontsize=8, ha="center", fontweight="bold", zorder=6)

    # Evento principal
    if 0 <= evt_pos < n:
        row_evt = df_win.iloc[evt_pos]
        if event == "entry":
            fp = entry.get("fill_price")
            if fp:
                ax.plot(evt_pos, fp, marker="^", color="#00BCD4",
                        markersize=10, zorder=7)
                ax.text(evt_pos, fp + offset, f"FILL\n{fp:.4f}",
                        color="#00BCD4", fontsize=7, ha="center", zorder=7)
        elif event == "tp":
            ep = entry.get("exit_price") or tp
            if ep:
                ax.plot(evt_pos, ep, marker="*", color="#4CAF50",
                        markersize=14, zorder=7)
                ax.text(evt_pos, ep + offset, f"✓ TP\n{ep:.4f}",
                        color="#4CAF50", fontsize=7, ha="center", zorder=7)
        elif event == "sl":
            ep = entry.get("exit_price") or sl
            if ep:
                ax.plot(evt_pos, ep, marker="v", color="#F44336",
                        markersize=10, zorder=7)
                ax.text(evt_pos, ep - offset * 2, f"✗ SL\n{ep:.4f}",
                        color="#F44336", fontsize=7, ha="center", zorder=7)

    # ── Eje X con fechas ──────────────────────────────────────────────────
    step = max(1, n // 10)
    ticks  = list(range(0, n, step))
    labels = [df_win.iloc[i]["date"].strftime("%m-%d %H:%M") for i in ticks]
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7, color="#aaaaaa")
    ax.tick_params(axis="y", colors="#aaaaaa", labelsize=7)
    ax.set_xlim(-0.5, n - 0.5)
    ax.grid(axis="y", color="#1e2230", lw=0.5, zorder=0)
    ax.spines[:].set_color("#2a2e39")

    slot   = entry.get("slot", "")
    score  = signal.get("score", "?")
    title  = (f"{symbol}  |  {signal['signal_id']}  |  slot={slot}  |  "
              f"{event.upper()}  |  score={score}")
    ax.set_title(title, color="#e0e0e0", fontsize=10, pad=10)
    ax.set_ylabel("Precio", color="#aaaaaa", fontsize=8)

    # ── Nombre del fichero ────────────────────────────────────────────────
    if event == "entry" and entry.get("fill_dt"):
        date_str = pd.Timestamp(entry["fill_dt"]).strftime("%Y%m%d")
    elif entry.get("exit_dt"):
        date_str = pd.Timestamp(entry["exit_dt"]).strftime("%Y%m%d")
    else:
        date_str = pd.Timestamp(signal["signal_dt"]).strftime("%Y%m%d")

    fname = f"{symbol}_{signal['signal_id']}_{slot}_{event}_{date_str}.png"
    out   = plots_dir / fname
    plt.tight_layout()
    plt.savefig(out, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close()
    print(f"  [PLOT] {out}")


def plot_market_structure(json_path: str, data_dir: str = "backtests_data"):
    """
    Genera PNGs con la estructura de mercado para cada entrada con fill.
    Guarda en logs/plots/. Puede llamarse de forma independiente.

    Args:
        json_path:  Ruta al JSON generado por run_backtest (ej. "logs/BTCUSDT.json")
        data_dir:   Carpeta raíz con datos históricos (para cargar el CSV 4h)
    """
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    symbol = data["symbol"]
    df_4h  = _load_4h_df(symbol, data_dir)

    plots_dir = Path("logs") / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)

    n_plots = 0
    for signal in data.get("signals", []):
        for entry in signal.get("entries", []):
            status = entry.get("status", "WAITING")
            if status not in ("TAKED", "STOP_LOSS_BROKEN", "FILLED"):
                continue

            # Plot en el momento del fill
            if entry.get("fill_dt"):
                _save_plot(symbol, signal, entry, df_4h, "entry", plots_dir)
                n_plots += 1

            # Plot en el momento del cierre (TP o SL)
            if entry.get("exit_dt"):
                event = "tp" if status == "TAKED" else "sl"
                _save_plot(symbol, signal, entry, df_4h, event, plots_dir)
                n_plots += 1

    print(f"\n  Total plots generados: {n_plots}  →  logs/plots/")


# ── CLI ────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Pipeline Backtest V2 — backtesting con velas 4h",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos:
  python pipeline_backtest_v2.py --symbol BTCUSDT --start 2024-01-01
  python pipeline_backtest_v2.py --symbol ETHUSDT --start 2023-01-01 --capital 5000
  python pipeline_backtest_v2.py --symbol SOLUSDT --start 2024-06-01 --threshold 20 --plot
        """
    )
    parser.add_argument("--symbol",    required=True, metavar="SYM",
                        help="Símbolo del activo (ej: BTCUSDT, ETHUSDT)")
    parser.add_argument("--start",     required=True, metavar="YYYY-MM-DD",
                        help="Fecha de inicio de la simulación")
    parser.add_argument("--capital",   type=float, default=1000.0, metavar="USDT",
                        help="Capital inicial en USDT (default: 1000)")
    parser.add_argument("--threshold", type=int,   default=50,   metavar="N",
                        help="Score mínimo para abrir entradas (default: 50)")
    parser.add_argument("--data-dir",  default="backtests_data", metavar="DIR",
                        help="Carpeta raíz de datos históricos (default: backtests_data)")
    parser.add_argument("--plot",      action="store_true",
                        help="Generar plots PNG tras el backtest")
    args = parser.parse_args()

    run_backtest(
        symbol=args.symbol,
        start_date=args.start,
        initial_capital=args.capital,
        score_threshold=args.threshold,
        data_dir=args.data_dir,
    )

    if args.plot:
        json_path = Path("logs") / f"{args.symbol}.json"
        if json_path.exists():
            plot_market_structure(str(json_path), data_dir=args.data_dir)
        else:
            print(f"  Aviso: no se encontró {json_path} para generar plots")


if __name__ == "__main__":
    main()
