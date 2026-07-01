"""
Pipeline Backtest Visual
========================
Backtesting visual con lightweight-charts sobre velas diarias.
Itera CSV vela a vela, muestra estructura IPDA (EQL, EQH, OB),
entradas LONG/SHORT con TP/SL y estadísticas en tiempo real.

Uso:
    python pipeline_test.py

Configuración: editar BACKTEST_CONFIG abajo.
"""

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from lightweight_charts import Chart

from app.brokers.market_data.provider import DataFormat
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Trend
from backtesting.colors import Colors
from backtesting.renders.level_renderer import LevelRenderer
from backtesting.renders.base_renderer import StructureRenderer
from backtesting.utils import prep_df
from config import settings
from models import EntryStatus, StrategyContext

import pipeline as P
from strategy import (initialize_ipda_target_elements, calc_stop_loss, calc_strategy_score,\
                          calc_take_proffit, initialize_ipda_target_elements)


# ══════════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class BacktestConfig:
    SYMBOL:           str   = "BTCUSDT"
    CSV_PATH:         str   = "marketdata/BTCUSDT_1d.csv"
    START_DATE:       str   = "2025-01-01"
    INITIAL_CAPITAL:  float = 1000.0
    SCORE_THRESHOLD:  int   = 50
    CANDLE_DELAY_MS:  int   = 80
    CHART_WIDTH:      int   = 1400
    CHART_HEIGHT:     int   = 800
    SAVE_CSV:         bool  = True
    SAVE_JSON:        bool  = True


BACKTEST_CONFIG = BacktestConfig()

# ══════════════════════════════════════════════════════════════════════════════
#  ESTADO DE TRADING
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class SimOrder:
    entry_id:    str
    slot:        str
    side:        Side
    limit_price: float
    quantity:    float
    filled:      bool = False
    fill_price:  float = 0.0
    fill_dt:     Any = None


@dataclass
class SimPosition:
    order:    SimOrder
    tp_price: float
    sl_price: float


SLOT_ALLOC = {"first_30": 0.30, "mid_40": 0.40, "last_30": 0.30}


class BacktestTracker:
    def __init__(self, config: BacktestConfig):
        self.config = config
        self.capital = config.INITIAL_CAPITAL
        self.n_tp = 0
        self.n_sl = 0
        self._signals: list[dict] = []
        self._trades: list[dict] = []
        logs = Path("logs")
        logs.mkdir(exist_ok=True)
        self._csv_path = logs / f"{config.SYMBOL}_test.csv"
        self._json_path = logs / f"{config.SYMBOL}_test.json"

    def _save(self):
        data = {
            "symbol": self.config.SYMBOL,
            "config": {
                "csv": self.config.CSV_PATH,
                "start": self.config.START_DATE,
                "capital": self.config.INITIAL_CAPITAL,
            },
            "signals": self._signals,
            "trades": self._trades,
            "summary": {
                "signals": len(self._signals),
                "trades": len(self._trades),
                "tp": self.n_tp,
                "sl": self.n_sl,
                "win_rate": round(self.n_tp / max(self.n_tp + self.n_sl, 1) * 100, 1),
                "capital_final": round(self.capital, 2),
                "pnl": round(self.capital - self.config.INITIAL_CAPITAL, 2),
            },
        }
        with open(self._json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)


# ══════════════════════════════════════════════════════════════════════════════
#  CHART MANAGER (single chart diario)
# ══════════════════════════════════════════════════════════════════════════════

class ChartManager:
    def __init__(self, config: BacktestConfig):
        self._cfg = config
        self._chart: Chart | None = None
        self._df: pd.DataFrame | None = None
        self._level: LevelRenderer | None = None
        self._struct: StructureRenderer | None = None
        self._last_context = None
        self._play_event = threading.Event()
        self._n_tp = 0
        self._n_sl = 0
        self._capital = config.INITIAL_CAPITAL
        self._trade_lines: dict[str, dict] = {}
        self.render_flags = {
            "BOS": True, "CHoCH": True, "EQL": True, "EQH": True,
            "OB": True, "FVG": True, "TZ": True, "Levels": True,
        }

    def _bar_dt(self, idx):
        if self._df is None or idx is None:
            return None
        idx = int(idx)
        if idx < 0 or idx >= len(self._df):
            return None
        return self._df.iloc[idx]["date"]

    def initialize(self, df: pd.DataFrame, context, start_idx: int):
        self._df = df
        chart_start = df["date"].iloc[0]
        chart_future = df["date"].iloc[-1] + timedelta(days=365)

        self._chart = Chart(width=self._cfg.CHART_WIDTH, height=self._cfg.CHART_HEIGHT)
        ch = self._chart
       
        self.__init_chart_style__()
        self.__init_top_bar__()
    
        # Cargar histórico
        hist = prep_df(df.iloc[:start_idx])
        if not hist.empty:
            ch.set(hist)

        # Renderers
        self._level = LevelRenderer(self, ch)
        self._struct = StructureRenderer(self, ch, is_daily=True)

        # Store refs needed by base_renderer
        self._chart_start = chart_start
        self._chart_future = chart_future

        # Niveles permanentes (solo se dibujan una vez al inicio)
        if self._level:
            self._level.draw(context)
        
        # Estructura IPDA inicial
        if self._struct:
            self._struct.draw(context)

    def __init_chart_style__(self):
        if self._chart is None:
            return
        ch = self._chart
        ch.layout(background_color="#131722", text_color="#cccccc", font_size=12)
        ch.grid(vert_enabled=False, horz_enabled=True)
        ch.candle_style(
            up_color="#26a69a",        down_color="#ef5350",
            border_up_color="#26a69a", border_down_color="#ef5350",
            wick_up_color="#26a69a",   wick_down_color="#ef5350",
        )
        
    def __init_top_bar__(self):
        if self._chart is None:
            return
        ch = self._chart
        ch.topbar.textbox("sym", f"  {self._cfg.SYMBOL} · Diario")
        ch.topbar.textbox("capital", f"Capital: ${self._cfg.INITIAL_CAPITAL:.2f}")
        ch.topbar.textbox("stats", "TP: 0W  SL: 0L  PnL: $0.00")
        ch.topbar.textbox("score", "Score: —")

        ch.topbar.button("PLAY", "Play", separator=True, align="right",
                         toggle=True, func=self._on_play_toggle)
        for name in ("BOS", "CHoCH", "EQL", "EQH", "OB", "FVG", "TZ", "Levels"):
            ch.topbar.button(name, name, separator=False, align="right",
                             toggle=True, func=self._make_toggle(name))       

    def start_display(self):
        self._chart.show(block=False)

    def run_event_loop(self):
        import asyncio
        asyncio.run(self._chart.show_async())

    def update_candle(self, row: pd.Series):
        bar = {
            "time": row["date"],
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row["volume"]),
        }
        self._chart.update(pd.Series(bar))

    def redraw_structure(self, context):
        """Agrega SOLO elementos nuevos de estructura IPDA sin limpiar lo existente."""
        self._last_context = context
        if self._struct:
            self._struct.draw_new(context)

    def _on_play_toggle(self, chart):
        if self._chart.topbar["PLAY"].value:
            self._play_event.set()
        else:
            self._play_event.clear()

    def wait_for_play(self):
        self._play_event.wait()

    def _make_toggle(self, flag_name: str):
        def cb(chart):
            self.render_flags[flag_name] = self._chart.topbar[flag_name].value
            self._redraw_all()
        return cb

    def _redraw_all(self):
        if self._last_context is None:
            return
        if self._level:
            self._level.draw(self._last_context)
        if self._struct:
            self._struct.clear()
            self._struct._drawn_ids.clear()
            self._struct.draw(self._last_context)

    def on_signal(self, signal_id: str, signal_dt, ob, eql_str, score: int,
                  entry_slots: dict, direction: str = "LONG"):
        pos = "above" if direction == "SHORT" else "below"
        arr = "arrow_down" if direction == "SHORT" else "arrow_up"
        self._chart.marker(
            time=signal_dt, position=pos, shape=arr,
            color=Colors.SIGNAL, text=f"{direction} s={score}",
        )
        labels = {"first_30": "E1", "mid_40": "E2", "last_30": "E3"}
        for slot, entry in entry_slots.items():
            if entry is None:
                continue
            entry_id = f"{signal_id}_{slot}"
            line = self._chart.horizontal_line(
                entry.price, color=Colors.ENTRY, width=1, style="dashed",
                text=f"{labels.get(slot, slot)} {entry.price:.2f}",
                axis_label_visible=True,
            )
            self._trade_lines[entry_id] = {
                "limit": line, "tp": None, "sl": None,
            }
        self._chart.topbar["score"].set(
            f"Score: {score}  {'SHORT' if direction == 'SHORT' else 'LONG'}  "
            f"OB: {'yes' if ob else 'no'}")

    def on_fill(self, entry_id: str, fill_price: float,
                tp_price: float, sl_price: float, candle_dt):
        self._chart.marker(
            time=candle_dt, position="above", shape="circle",
            color=Colors.FILL, text=f"FILL {fill_price:.2f}",
        )
        td = self._trade_lines.get(entry_id, {})
        if td.get("limit"):
            try:
                td["limit"].delete()
            except Exception:
                pass
            td["limit"] = None
        td["tp"] = self._chart.horizontal_line(
            tp_price, color=Colors.TP, width=1, style="dashed",
            text=f"TP {tp_price:.2f}", axis_label_visible=True,
        )
        td["sl"] = self._chart.horizontal_line(
            sl_price, color=Colors.SL, width=1, style="dashed",
            text=f"SL {sl_price:.2f}", axis_label_visible=True,
        )
        self._trade_lines[entry_id] = td

    def on_tp_hit(self, entry_id: str, exit_price: float, pnl: float, candle_dt):
        self._close_trade(entry_id, exit_price, candle_dt,
                          Colors.TP, "arrow_up", f"TP +${pnl:.2f}")
        self._n_tp += 1
        self._update_stats()

    def on_sl_hit(self, entry_id: str, exit_price: float, pnl: float, candle_dt):
        self._close_trade(entry_id, exit_price, candle_dt,
                          Colors.SL, "arrow_down", f"SL ${pnl:.2f}")
        self._n_sl += 1
        self._update_stats()

    def on_cancel(self, signal_id: str):
        """Elimina las líneas de entrada de una señal cancelada (no las de fills)."""
        prefix = f"{signal_id}_"
        for entry_id in list(self._trade_lines.keys()):
            if entry_id.startswith(prefix):
                td = self._trade_lines[entry_id]
                if td.get("limit"):
                    try:
                        td["limit"].delete()
                    except Exception:
                        pass
                # Si solo tenía limit (sin fill), eliminar del tracking
                if td.get("tp") is None and td.get("sl") is None:
                    del self._trade_lines[entry_id]

    def update_capital(self, capital: float):
        self._capital = capital
        self._update_stats()

    def _close_trade(self, entry_id: str, exit_price: float, candle_dt,
                     color: str, shape: str, text: str):
        td = self._trade_lines.get(entry_id, {})
        for key in ("limit", "tp", "sl"):
            if td.get(key):
                try:
                    td[key].delete()
                except Exception:
                    pass
                td[key] = None
        self._chart.marker(
            time=candle_dt, position="above", shape=shape,
            color=color, text=f"{text} {exit_price:.2f}",
        )
        self._trade_lines[entry_id] = td

    def _update_stats(self):
        pnl = self._capital - self._cfg.INITIAL_CAPITAL
        wr = self._n_tp / max(self._n_tp + self._n_sl, 1) * 100
        self._chart.topbar["capital"].set(f"Capital: ${self._capital:.2f}")
        self._chart.topbar["stats"].set(
            f"TP: {self._n_tp}W  SL: {self._n_sl}L  WR: {wr:.0f}%  PnL: ${pnl:+.2f}"
        )


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _load_csv(config: BacktestConfig) -> pd.DataFrame:
    df = pd.read_csv(config.CSV_PATH, parse_dates=["date"])
    df.columns = [c.lower() for c in df.columns]
    df["date"] = pd.to_datetime(df["date"], utc=True)
    df = df.sort_values("date").reset_index(drop=True)
    print(f"  Cargado {config.CSV_PATH}: {len(df)} velas "
          f"({df['date'].iloc[0].date()} → {df['date'].iloc[-1].date()})")
    return df


def _kline_msg(dt, o, h, l, c, v, symbol: str, interval: str = "1d") -> dict:
    ts = int(dt.timestamp() * 1000) if hasattr(dt, "timestamp") else int(dt)
    interval_ms = 86_400_000
    return {"k": {"t": ts, "T": ts + interval_ms - 1, "s": symbol, "i": interval,
                  "f": 0, "L": 0, "o": str(o), "c": str(c), "h": str(h),
                  "l": str(l), "v": str(v), "n": 0, "x": True,
                  "q": "0", "V": "0", "Q": "0", "B": "0"}}


def _find_entry(context, order) -> Any:
    for attr in ("entry_first_30", "entry_40", "entry_last_30"):
        e = getattr(context, attr, None)
        if e and abs(e.price - order.limit_price) < 1e-6 and abs(e.quantity - order.quantity) < 1e-6:
            return e
    return None


def _print_event(tag: str, *lines: str):
    print(f"\n  [{tag}]  " + lines[0])
    for l in lines[1:]:
        print(f"          {l}")


# ══════════════════════════════════════════════════════════════════════════════
#  SIMULACIÓN
# ══════════════════════════════════════════════════════════════════════════════

def _simulation_thread(config: BacktestConfig, chart_mgr: ChartManager,
                       tracker: BacktestTracker, df: pd.DataFrame,
                       start_idx: int):
    
    total = len(df)

    # Setup provider + broker
    provider = CsvProvider(df, start_idx)
    P.broker = SimBroker(provider)
    P.context = StrategyContext(start=df["date"].iloc[0])
    P.candle_df = df.iloc[:start_idx].copy()
    P.start = df["date"].iloc[0]
    P.feed = None

    fractal = Fractal(
        high=float(df["high"].iloc[:start_idx].max() * 1.1),
        low=float(df["low"].iloc[:start_idx].min() * 0.9),
        trend=Trend.BULLISH,
        start_date=df["date"].iloc[0],
    )
    P.context.fractal = fractal

    P.context.daily_candle_df = provider.get_historical_candles(
        config.SYMBOL, interval="1d", format=DataFormat.OHLCV)
    initialize_ipda_target_elements(P.context)

    chart_mgr.redraw_structure(P.context)

    sim_orders: list[SimOrder] = []
    open_positions: list[SimPosition] = []
    signal_counter = 0
    last_signal_id = ""
    last_signal_idx = -1
    stale_limit = 90

    for idx in range(start_idx, total):
        chart_mgr.wait_for_play()
        row = df.iloc[idx]
        ct = row["date"]
        o, h, l, c, v = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]), float(row["volume"]))

        # Solo exponer datos hasta la vela anterior (evitar look-ahead)
        provider.set_visible_to(idx - 1)
        P.candle_df = pd.concat([P.candle_df, pd.DataFrame([row])], ignore_index=True)
        chart_mgr.update_candle(row)

        # ── Fills ──────────────────────────────────────────────
        for order in list(sim_orders):
            if order.filled:
                continue
            touched = ((order.side == Side.BUY and l <= order.limit_price) or
                       (order.side == Side.SELL and h >= order.limit_price))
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
            tp_price = calc_take_proffit(entry, daily_df)
            sl_price, _ = calc_stop_loss(P.context, entry)
            entry.tp_price = tp_price
            entry.sl_price = sl_price

            open_positions.append(SimPosition(order=order, tp_price=tp_price, sl_price=sl_price))

            fill_value = order.quantity * order.fill_price
            if order.side == Side.SELL:
                tracker.capital += fill_value
            else:
                tracker.capital -= fill_value

            chart_mgr.on_fill(order.entry_id, order.fill_price,
                              tp_price, sl_price, ct)
            chart_mgr.update_capital(tracker.capital)

            dir_str = "LONG" if order.side == Side.BUY else "SHRT"
            _print_event(
                f"{str(ct)[:16]}  FILL {dir_str}",
                f"{order.entry_id}  fill={order.fill_price:.4f}",
                f"TP={tp_price:.4f}  SL={sl_price:.4f}  "
                f"val=${fill_value:.2f}",
            )

        sim_orders = [o for o in sim_orders if not o.filled]

        # ── TP / SL ────────────────────────────────────────────
        for pos in list(open_positions):
            side = pos.order.side
            tp_hit = ((side == Side.BUY and h >= pos.tp_price) or
                      (side == Side.SELL and l <= pos.tp_price))
            sl_hit = (not tp_hit and
                      ((side == Side.BUY and l <= pos.sl_price) or
                       (side == Side.SELL and h >= pos.sl_price)))
            if not (tp_hit or sl_hit):
                continue

            event = "tp" if tp_hit else "sl"
            exit_price = pos.tp_price if tp_hit else pos.sl_price
            pnl = (exit_price - pos.order.fill_price) * pos.order.quantity
            if side == Side.SELL:
                pnl = -pnl

            entry = _find_entry(P.context, pos.order)
            if entry:
                entry.status = EntryStatus.TAKED if tp_hit else EntryStatus.STOP_lOSS_BROKEN

            if order.side == Side.SELL:
                tracker.capital -= pos.order.quantity * exit_price
            else:
                tracker.capital += pos.order.quantity * exit_price

            if tp_hit:
                tracker.n_tp += 1
                chart_mgr.on_tp_hit(pos.order.entry_id, exit_price, pnl, ct)
                tag = "TP HIT"
            else:
                tracker.n_sl += 1
                chart_mgr.on_sl_hit(pos.order.entry_id, exit_price, pnl, ct)
                tag = "SL HIT"
            chart_mgr.update_capital(tracker.capital)

            dir_str = "LONG" if side == Side.BUY else "SHRT"
            _print_event(
                f"{str(ct)[:16]}  {tag} {dir_str}",
                f"{pos.order.entry_id}  exit={exit_price:.4f}",
                f"PnL=${pnl:+.2f}  capital=${tracker.capital:.2f}",
            )

            open_positions.remove(pos)
            _maybe_reset(P, sim_orders, open_positions, chart_mgr, last_signal_id)

        # ── Pipeline ───────────────────────────────────────────
        prev_n = P.context.amount_of_entries
        pre_daily_dt = P.context.last_daily_candle_datetime

        P.capital = tracker.capital
        P.on_4h_kline(_kline_msg(ct, o, h, l, c, v, config.SYMBOL, "1d"))

        post_daily_dt = P.context.last_daily_candle_datetime
        if post_daily_dt != pre_daily_dt and post_daily_dt is not None:
            chart_mgr.redraw_structure(P.context)

        if P.context.amount_of_entries > prev_n:
            tick = Candle(config.SYMBOL, "1d",
                          open_time=ct, open=o, high=h, low=l, close=c,
                          volume=v, is_closed=True)
            score, structure = calc_strategy_score(tick, P.candle_df, P.context)

            if score >= config.SCORE_THRESHOLD:
                signal_counter += 1
                signal_id = f"{config.SYMBOL}_TEST_{signal_counter:04d}"
                last_signal_id = signal_id
                last_signal_idx = idx

                entry_slots = {
                    "first_30": P.context.entry_first_30,
                    "mid_40": P.context.entry_40,
                    "last_30": P.context.entry_last_30,
                }

                for slot, entry in entry_slots.items():
                    if entry is None:
                        continue
                    eid = f"{signal_id}_{slot}"
                    sim_orders.append(SimOrder(
                        entry_id=eid, slot=slot, side=entry.side,
                        limit_price=entry.price, quantity=entry.quantity,
                    ))

                ob = structure.get("order_block")
                eql = structure.get("equal")
                ob_str = f"OB [{ob.bottom:.2f}–{ob.top:.2f}]" if ob else "—"
                eql_str = f"{eql.price:.2f}" if eql else "—"
                side_str = structure.get("side", P.context.side)
                direction = "LONG" if side_str == Side.BUY else "SHORT"

                chart_mgr.on_signal(signal_id, ct, ob, eql_str, score,
                                    entry_slots, direction=direction)

                _print_event(
                    f"{str(ct)[:16]}  SEÑAL {direction:5s} {signal_id}",
                    f"score={score}  EQL={eql_str}  {ob_str}",
                    *(f"  → {slot} @ {e.price:.4f}"
                      for slot, e in entry_slots.items() if e),
                )

        # ── Stale cleanup ──────────────────────────────────────
        if (P.context.amount_of_entries > 0 and
                P.context.amount_filled_entries == 0 and
                last_signal_idx > 0 and
                (idx - last_signal_idx) > stale_limit):
            if last_signal_id:
                chart_mgr.on_cancel(last_signal_id)
            P.context.cancel_pending_entries(P.broker)
            P.context.reset()
            sim_orders.clear()
            open_positions.clear()
            last_signal_id = ""
            last_signal_idx = -1
            print(f"  [STALE] Órdenes canceladas @ {str(ct)[:10]}")

        # ── Delay ──────────────────────────────────────────────
        if config.CANDLE_DELAY_MS > 0:
            time.sleep(config.CANDLE_DELAY_MS / 1000)

        elapsed = idx - start_idx + 1
        if elapsed % 200 == 0 or idx == total - 1:
            print(f"  [{elapsed}/{total - start_idx}]  "
                  f"pend={len(sim_orders)}  pos={len(open_positions)}  "
                  f"capital=${tracker.capital:.2f}")

    # ── Fin ────────────────────────────────────────────────────
    tracker._save()
    end_date = str(df["date"].iloc[-1].date())
    pnl = tracker.capital - config.INITIAL_CAPITAL
    wr = tracker.n_tp / max(tracker.n_tp + tracker.n_sl, 1) * 100
    sep = "═" * 65
    print(f"\n{sep}")
    print(f"  COMPLETADO  {config.SYMBOL}")
    print(f"  Velas: {total - start_idx}")
    print(f"  Señales: {signal_counter}")
    print(f"  Fills: {sum(1 for o in sim_orders if o.filled)}")
    print(f"  TP: {tracker.n_tp}W  |  SL: {tracker.n_sl}L  |  WR: {wr:.1f}%")
    print(f"  PnL Total: ${pnl:+.2f}")
    print(f"  Capital: ${config.INITIAL_CAPITAL:.2f} → ${tracker.capital:.2f}")
    if config.SAVE_JSON:
        print(f"  JSON: logs/{config.SYMBOL}_test.json")
    print(f"{sep}")
    print("\n  Cierra la ventana del navegador para terminar.")


def _maybe_reset(P, sim_orders: list, open_positions: list,
                 chart_mgr=None, last_signal_id="") -> bool:
    all_closed = all(
        e.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN)
        for e in P.context.entries
    ) if P.context.entries else False
    if P.context.amount_taked_entries >= 1 or all_closed:
        if chart_mgr and last_signal_id:
            chart_mgr.on_cancel(last_signal_id)
        P.context.cancel_pending_entries(P.broker)
        P.context.reset()
        sim_orders.clear()
        open_positions.clear()
        return True
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  CSV PROVIDER + SIMBROKER
# ══════════════════════════════════════════════════════════════════════════════

class CsvProvider:
    """Provee datos desde el DataFrame cargado, con visibilidad progresiva."""
    def __init__(self, df: pd.DataFrame, start_idx: int):
        self._full_df = df
        self._visible_idx = start_idx - 1  # última vela visible (contexto)

    def set_visible_to(self, idx: int):
        self._visible_idx = idx

    def _visible(self) -> pd.DataFrame:
        return self._full_df.iloc[:self._visible_idx + 1]

    def get_historical_candles(self, symbol, interval, start=None, end=None,
                                limit=None, format=DataFormat.OHLCV):
        df = self._visible()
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

    def get_last_candles(self, s, i, l):
        return self.get_historical_candles(s, i, limit=l, format=DataFormat.CANDLE)

    def get_last_price(self, s):
        df = self._visible()
        return float(df["close"].iloc[-1]) if not df.empty else 0.0

    def get_order_book(self, s, l=20):
        return {"bids": [], "asks": []}

    def async_get_candles(self, s, i, l):
        pass


class SimBroker:
    def __init__(self, provider: CsvProvider):
        self.market_data_provider = provider
        self._oco_seq = 0
        self._order_counter = 0

    def place_order(self, req):
        self._order_counter += 1
        return (
            OrderAck(client_order_id=req.client_order_id or f"sim-{self._order_counter}",
                     symbol=req.symbol, side=req.side, status=OrderStatus.NEW,
                     exchange_order_id=100000 + self._order_counter),
            [],
        )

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
        pass


# ══════════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def main(config: BacktestConfig = BACKTEST_CONFIG):
    sep = "═" * 65
    print(f"\n{sep}")
    print(f"  Pipeline Backtest Visual — {config.SYMBOL} 1d")
    print(f"  Capital: ${config.INITIAL_CAPITAL:.2f}  "
          f"Score mín: {config.SCORE_THRESHOLD}  "
          f"Delay: {config.CANDLE_DELAY_MS}ms/vela")
    print(f"{sep}\n")

    df = _load_csv(config)
    start_ts = pd.Timestamp(config.START_DATE, tz="UTC")
    mask = df["date"] >= start_ts
    if not mask.any():
        raise ValueError(f"Sin datos desde {config.START_DATE}")
    start_idx = int(df.index[mask][0])

    print(f"  Contexto IPDA: {start_idx} velas "
          f"({df['date'].iloc[0].date()} → {df['date'].iloc[start_idx-1].date()})")
    print(f"  Simulación: {df['date'].iloc[start_idx].date()} → "
          f"{df['date'].iloc[-1].date()}")
    print(f"  Velas: {len(df) - start_idx}\n")

    # Contexto inicial
    ctx_init = StrategyContext(start=df["date"].iloc[0])
    ctx_init.daily_candle_df = df.iloc[:start_idx].copy()
   
    initialize_ipda_target_elements(ctx_init)
    ctx_init.fractal = Fractal(
        high=float(df["high"].iloc[:start_idx].max() * 1.1),
        low=float(df["low"].iloc[:start_idx].min() * 0.9),
        trend=Trend.BULLISH,
        start_date=df["date"].iloc[0],
    )
    # La tendencia la determina el SMCIndicator automáticamente
    # Si es BULLISH → LONG, si es BEARISH → SHORT

    tracker = BacktestTracker(config)
    chart_mgr = ChartManager(config)
    chart_mgr.initialize(df, ctx_init, start_idx)

    chart_mgr.start_display()

    t = threading.Thread(
        target=_simulation_thread,
        args=(config, chart_mgr, tracker, df, start_idx),
        daemon=True,
    )
    t.start()
    chart_mgr.run_event_loop()


if __name__ == "__main__":
    main()
