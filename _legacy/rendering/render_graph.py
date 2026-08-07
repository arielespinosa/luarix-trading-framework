from __future__ import annotations

import threading
import time
from datetime import datetime

import numpy as np
import pandas as pd
from lightweight_charts import Chart

from app.contexts import StrategyContext
from app.core.models.orders import Entry, EntryStatus
from app.rendering.utils import candle_to_bar


class RenderGraph:
    WIDTH = 1400
    HEIGHT = 800
    PLAY_INTERVAL = 0.2

    def __init__(self, context: StrategyContext, start_idx_4h: int):
        self.context = context
        self._start_idx_4h = start_idx_4h
        self._current_idx_4h = start_idx_4h
        self._initial_capital = context.capital

        self.chart: Chart | None = None
        self._current_tf = "1d"
        self._current_idx_1d = self._calc_idx_1d(start_idx_4h)
        self._playing = False
        self._running = False
        self._play_event = threading.Event()
        self._play_event.clear()

        # Drawing object tracking
        self._ob_objects: list = []
        self._eqh_objects: list = []
        self._eql_objects: list = []
        self._eqh_marker_ids: list[str] = []
        self._eql_marker_ids: list[str] = []
        self._eqh_drawn_ids: set = set()
        self._eql_drawn_ids: set = set()
        self._show_ob = False
        self._show_eqh = False
        self._show_eql = False
        self._show_volume = False
        self._trades: dict = {}
        self._tp_count = 0
        self._sl_count = 0
        self._render_lock = threading.Lock()
        self._last_drawn_date: datetime | None = None

    # ── Internal helpers ─────────────────────────────────────────────────

    @property
    def daily_candle_df(self) -> pd.DataFrame:
        return self.context.daily_candle_df

    @property
    def four_hour_df(self) -> pd.DataFrame:
        return self.context.hourly_4_candle_df

    def _calc_idx_1d(self, idx_4h: int) -> int:
        df = self.four_hour_df
        if idx_4h <= 0 or idx_4h >= len(df):
            return 0
        return int(np.searchsorted(self.daily_candle_df["date"], df.iloc[idx_4h]["date"], side="right"))

    @staticmethod
    def _candle_idx(df: pd.DataFrame, target_time, side: str = "left") -> int:
        return int(np.searchsorted(df["date"], target_time, side=side))

    # ── Active TF selectors ──────────────────────────────────────────────

    def get_active_df(self):
        return self.daily_candle_df if self._current_tf == "1d" else self.four_hour_df

    def get_active_idx(self):
        return self._current_idx_1d if self._current_tf == "1d" else self._current_idx_4h

    # ── Display ──────────────────────────────────────────────────────────

    def show(self):
        self.chart = Chart(width=self.WIDTH, height=self.HEIGHT)

        self.chart.topbar.textbox("symbol", f"{self.context.symbol}")
        self.chart.topbar.textbox("date", "-")
        self.chart.topbar.textbox("capital", "Bal: $0.00")
        self.chart.topbar.textbox("pnl", "PnL: $0.00")
        self.chart.topbar.textbox("stats", "TP:0  SL:0  WR:0%")
        self.chart.topbar.button("tf_1d", "[1d]", func=lambda c: self._switch_tf("1d"))
        self.chart.topbar.button("tf_4h", "4h", func=lambda c: self._switch_tf("4h"))
        self.chart.topbar.button("play", "Play", toggle=True, func=self._on_play, align="right")
        self.chart.topbar.button("toggle_ob", "OB", toggle=True, func=self._on_toggle_ob, align="right")
        self.chart.topbar.button("toggle_eqh", "EQH", toggle=True, func=self._on_toggle_eqh, align="right")
        self.chart.topbar.button("toggle_eql", "EQL", toggle=True, func=self._on_toggle_eql, align="right")
        self.chart.topbar.button("toggle_vol", "VOL", toggle=True, func=self._on_toggle_volume, align="right")

        df = self.get_active_df()
        hist = df.iloc[: self.get_active_idx()].rename(columns={"date": "time"})
        if not hist.empty:
            self.chart.set(hist)
        self.chart.topbar["toggle_ob"].value = False
        self.chart.topbar["toggle_vol"].value = True
        self._draw_indicators()
        self._update_info()
        self._running = True
        try:
            self.chart.show(block=True)
        finally:
            self._running = False
            self._play_event.set()

    # ── Play control (called from backtester thread) ─────────────────────

    def _on_play(self, _chart):
        self._playing = self.chart.topbar["play"].value
        if self._playing:
            self._play_event.set()

    def wait_next(self) -> bool:
        """Block while paused; returns False if chart was closed."""
        if not self._running:
            return False
        if not self._playing:
            self._play_event.clear()
            self._play_event.wait()
            return self._running
        else:
            time.sleep(self.PLAY_INTERVAL)
            return self._running

    # ── Advance chart (called from backtester per candle) ────────────────

    def advance_to(self, idx_4h: int):
        if idx_4h >= len(self.four_hour_df):
            return

        with self._render_lock:
            row_4h = self.four_hour_df.iloc[idx_4h]
            old_idx_1d = self._current_idx_1d
            self._current_idx_1d = self._candle_idx(self.daily_candle_df, row_4h["date"], side="right")

            candle_date = row_4h["date"].date() if hasattr(row_4h["date"], "date") else row_4h["date"]
            is_new_day = candle_date != self._last_drawn_date
            if is_new_day:
                self._last_drawn_date = candle_date

            if self._current_tf == "4h":
                self.chart.update(pd.Series(candle_to_bar(row_4h)))
            elif self._current_tf == "1d" and self._current_idx_1d > old_idx_1d:
                row_1d = self.daily_candle_df.iloc[self._current_idx_1d - 1]
                self.chart.update(pd.Series(candle_to_bar(row_1d)))

            self._current_idx_4h = idx_4h + 1
            self._update_info()
            if is_new_day:
                self._draw_indicators()

    # ── Entry drawing lifecycle (called from backtester) ─────────────────

    def on_entry_placed(self, entry: Entry):
        self.draw_pending_entry(entry)

    def on_entry_filled(self, entry: Entry, candle_dt):
        self.draw_fill_entry(entry, candle_dt)

    def on_tp_hit(self, entry: Entry, candle_dt):
        self._tp_count += 1
        self.draw_tp_hit(entry, candle_dt)
        self._update_stats()

    def on_sl_hit(self, entry: Entry, candle_dt):
        self._sl_count += 1
        self.draw_sl_hit(entry, candle_dt)
        self._update_stats()

    # ── Info ─────────────────────────────────────────────────────────────

    def _update_info(self):
        idx = self.get_active_idx()
        df = self.get_active_df()
        dt = df.iloc[idx - 1]["date"].strftime("%Y-%m-%d") if idx > 0 else "-"
        self.chart.topbar["date"].set(dt)
        self._update_stats()

    def _update_stats(self):
        cap = self.context.capital
        pnl = cap - self._initial_capital
        total = self._tp_count + self._sl_count
        win_rate_pct = round(self._tp_count / total * 100) if total > 0 else 0
        self.chart.topbar["capital"].set(f"Bal: ${cap:,.2f}")
        self.chart.topbar["pnl"].set(f"PnL: ${pnl:+,.2f}")
        self.chart.topbar["stats"].set(f"TP:{self._tp_count}  SL:{self._sl_count}  WR:{win_rate_pct}%")

    # ── TF switch ───────────────────────────────────────────────────────

    def _switch_tf(self, tf: str):
        if tf == self._current_tf:
            return

        with self._render_lock:
            self._current_tf = tf
            self.chart.topbar["tf_1d"].set("[1d]" if tf == "1d" else "1d")
            self.chart.topbar["tf_4h"].set("[4h]" if tf == "4h" else "4h")

            self._delete_and_clear(self._ob_objects)
            self._delete_and_clear(self._eqh_objects)
            self._delete_and_clear(self._eql_objects)
            self._eqh_marker_ids.clear()
            self._eql_marker_ids.clear()
            self._eqh_drawn_ids.clear()
            self._eql_drawn_ids.clear()
            for td in self._trades.values():
                for key in ("limit", "tp", "sl"):
                    if td.get(key):
                        try: td[key].delete()
                        except Exception: pass
                        td[key] = None
                td["markers"] = []
            self.chart.markers.clear()
            self.chart._update_markers()

            df = self.get_active_df()
            hist = df.iloc[: self.get_active_idx()].rename(columns={"date": "time"})
            if not hist.empty:
                self.chart.set(hist)
            self._redraw_trades()
            self._draw_indicators()
            self._update_info()

    # ── Drawing ─────────────────────────────────────────────────────────

    def _draw_indicators(self):
        idx = self._current_idx_1d
        if idx <= 0 or self.daily_candle_df is None:
            return
        now = self.daily_candle_df.iloc[idx - 1]["date"]

        if self._show_ob:
            self._delete_and_clear(self._ob_objects)
            for ob in self.context.order_blocks:
                if ob.bar_index >= self._current_idx_4h:
                    continue
                border = "#3179f5" if ob.direction == 1 else "#f77c80"
                fill = "rgba(49,121,245,0.20)" if ob.direction == 1 else "rgba(247,124,128,0.20)"
                obj = self.draw_box(ob.timestamp, ob.bottom, now, ob.top, border, fill)
                if obj:
                    self._ob_objects.append(obj)

        if self._show_eqh:
            self._delete_and_clear(self._eqh_objects)
            self._clear_eq_markers(self._eqh_marker_ids)
            self._eqh_drawn_ids.clear()
            for eqh in self.context.equal_highs:
                if eqh.second_index >= idx:
                    continue
                order_id = f"eh_{eqh.first_index}_{eqh.second_index}_{eqh.price}"
                if order_id in self._eqh_drawn_ids:
                    continue
                self._eqh_drawn_ids.add(order_id)
                t1 = eqh.first_time or self._bar_dt(eqh.first_index)
                t2 = eqh.second_time or self._bar_dt(eqh.second_index)
                if t1 is not None and t2 is not None:
                    objs = self.draw_eqh(eqh.price, t1, t2)
                    self._eqh_objects.extend(objs)

        if self._show_eql:
            self._delete_and_clear(self._eql_objects)
            self._clear_eq_markers(self._eql_marker_ids)
            self._eql_drawn_ids.clear()
            for eql in self.context.equal_lows:
                if eql.second_index >= idx:
                    continue
                order_id = f"el_{eql.first_index}_{eql.second_index}_{eql.price}"
                if order_id in self._eql_drawn_ids:
                    continue
                self._eql_drawn_ids.add(order_id)
                t1 = eql.first_time or self._bar_dt(eql.first_index)
                t2 = eql.second_time or self._bar_dt(eql.second_index)
                if t1 is not None and t2 is not None:
                    objs = self.draw_eql(eql.price, t1, t2)
                    self._eql_objects.extend(objs)

    def _bar_dt(self, idx: int):
        if self.daily_candle_df is None or idx < 0 or idx >= len(self.daily_candle_df):
            return None
        return self.daily_candle_df.iloc[idx]["date"]

    def _delete_and_clear(self, obj_list: list):
        for obj in obj_list:
            try: obj.delete()
            except Exception: pass
        obj_list.clear()

    def _clear_eq_markers(self, marker_ids: list[str]):
        if not self.chart:
            marker_ids.clear()
            return
        for mid in marker_ids:
            self.chart.markers.pop(mid, None)
        self.chart._update_markers()
        marker_ids.clear()

    # ── Primitives ──────────────────────────────────────────────────────

    def draw_eqh(self, price, first_time, second_time) -> list:
        if not self.chart:
            return []
        line = self.chart.trend_line(first_time, price, second_time, price, line_color="#FF6347", width=2, style="solid")
        mid = self.chart.marker(time=second_time, position="above", shape="arrow_down", color="#FF6347", text=" EQH")
        self._eqh_marker_ids.append(mid)
        return [line]

    def draw_eql(self, price, first_time, second_time) -> list:
        if not self.chart:
            return []
        line = self.chart.trend_line(first_time, price, second_time, price, line_color="#7CFC00", width=2, style="solid")
        mid = self.chart.marker(time=second_time, position="below", shape="arrow_up", color="#7CFC00", text=" EQL")
        self._eql_marker_ids.append(mid)
        return [line]

    def draw_box(self, start_time, start_value, end_time, end_value, color, fill_color, width=1):
        if not self.chart:
            return None
        return self.chart.box(start_time, start_value, end_time, end_value, color=color, fill_color=fill_color, width=width)

    # ── Trade drawing ───────────────────────────────────────────────────

    def draw_pending_entry(self, entry: Entry):
        with self._render_lock:
            order_id = entry.client_order_id
            old = self._trades.get(order_id)
            if old and old.get("limit"):
                try: old["limit"].delete()
                except Exception: pass
            line = self.chart.horizontal_line(
                entry.price, color="#64B5F6", width=1, style="dashed",
                text=f"LMT ${entry.price:.2f}", axis_label_visible=True,
            )
            self._trades[order_id] = {
                "entry": entry, "limit": line, "tp": None, "sl": None, "markers": [],
                "fill_time": None, "tp_time": None, "sl_time": None,
            }
        return line

    def draw_fill_entry(self, entry: Entry, candle_time):
        with self._render_lock:
            order_id = entry.client_order_id
            td = self._trades.get(order_id, {})
            td.setdefault("entry", entry)
            td.setdefault("markers", [])
            if td.get("limit"):
                try: td["limit"].delete()
                except Exception: pass
            marker = self.chart.marker(time=candle_time, position="below", shape="circle", color="#00BCD4", text=f"FILL ${entry.price:.2f}")
            tp_line = self.chart.horizontal_line(entry.tp_price, color="#089981", width=1, style="dashed",
                text=f"TP ${entry.tp_price:.2f}", axis_label_visible=True) if entry.tp_price else None
            sl_line = self.chart.horizontal_line(entry.sl_price, color="#F44336", width=1, style="dashed",
                text=f"SL ${entry.sl_price:.2f}", axis_label_visible=True) if entry.sl_price else None
            td.update({"limit": None, "tp": tp_line, "sl": sl_line, "fill_time": candle_time})
            td["markers"] = td.get("markers", []) + [marker]
            self._trades[order_id] = td

    def draw_tp_hit(self, entry: Entry, candle_time):
        with self._render_lock:
            order_id = entry.client_order_id
            td = self._trades.get(order_id, {})
            td.setdefault("markers", [])
            for key in ("tp", "sl"):
                if td.get(key):
                    try: td[key].delete()
                    except Exception: pass
            marker = self.chart.marker(time=candle_time, position="above", shape="arrow_up", color="#089981", text=f"TP_${entry.tp_price:.2f}")
            td["markers"].append(marker)
            td["tp"] = td["sl"] = None
            td["tp_time"] = candle_time

    def draw_sl_hit(self, entry: Entry, candle_time):
        with self._render_lock:
            order_id = entry.client_order_id
            td = self._trades.get(order_id, {})
            td.setdefault("markers", [])
            for key in ("tp", "sl"):
                if td.get(key):
                    try: td[key].delete()
                    except Exception: pass
            marker = self.chart.marker(time=candle_time, position="below", shape="arrow_down", color="#F44336", text=f"SL_${entry.sl_price:.2f}")
            td["markers"].append(marker)
            td["tp"] = td["sl"] = None
            td["sl_time"] = candle_time

    # ── Trade redraw (on TF switch) ─────────────────────────────────────

    def _redraw_trades(self):
        df = self.get_active_df()
        for order_id, td in list(self._trades.items()):
            entry = td.get("entry")
            if entry is None:
                continue
            if entry.status == EntryStatus.NEW:
                td["limit"] = self.chart.horizontal_line(
                    entry.price, color="#64B5F6", width=1, style="dashed",
                    text=f"LMT ${entry.price:.2f}", axis_label_visible=True,
                )

            elif entry.status == EntryStatus.FILLED:
                idx = self._candle_idx(df, td["fill_time"], side="right") - 1 if td["fill_time"] else -1
                if 0 <= idx < len(df):
                    td["markers"].append(self.chart.marker(time=df.iloc[idx]["date"], position="below",
                        shape="circle", color="#00BCD4", text=f"FILL ${entry.price:.2f}"))
                td["tp"] = self.chart.horizontal_line(entry.tp_price, color="#089981", width=1, style="dashed",
                    text=f"TP ${entry.tp_price:.2f}", axis_label_visible=True) if entry.tp_price else None
                td["sl"] = self.chart.horizontal_line(entry.sl_price, color="#F44336", width=1, style="dashed",
                    text=f"SL ${entry.sl_price:.2f}", axis_label_visible=True) if entry.sl_price else None

            elif entry.status == EntryStatus.TAKED:
                idx_fill = self._candle_idx(df, td["fill_time"], side="right") - 1 if td["fill_time"] else -1
                idx_tp = self._candle_idx(df, td["tp_time"], side="right") - 1 if td["tp_time"] else -1
                if 0 <= idx_fill < len(df):
                    td["markers"].append(self.chart.marker(time=df.iloc[idx_fill]["date"], position="below",
                        shape="circle", color="#00BCD4", text=f"FILL ${entry.price:.2f}"))
                if 0 <= idx_tp < len(df):
                    td["markers"].append(self.chart.marker(time=df.iloc[idx_tp]["date"], position="above",
                        shape="arrow_up", color="#089981", text=f"TP_${entry.tp_price:.2f}"))

            elif entry.status == EntryStatus.STOP_lOSS_BROKEN:
                idx_fill = self._candle_idx(df, td["fill_time"], side="right") - 1 if td["fill_time"] else -1
                idx_sl = self._candle_idx(df, td["sl_time"], side="right") - 1 if td["sl_time"] else -1
                if 0 <= idx_fill < len(df):
                    td["markers"].append(self.chart.marker(time=df.iloc[idx_fill]["date"], position="below",
                        shape="circle", color="#00BCD4", text=f"FILL ${entry.price:.2f}"))
                if 0 <= idx_sl < len(df):
                    td["markers"].append(self.chart.marker(time=df.iloc[idx_sl]["date"], position="below",
                        shape="arrow_down", color="#F44336", text=f"SL_${entry.sl_price:.2f}"))

    # ── Toggles ─────────────────────────────────────────────────────────

    def _on_toggle_ob(self, _chart):
        with self._render_lock:
            self._show_ob = self.chart.topbar["toggle_ob"].value
            if self._show_ob:
                self._draw_indicators()
            else:
                self._delete_and_clear(self._ob_objects)

    def _on_toggle_eqh(self, _chart):
        with self._render_lock:
            self._show_eqh = self.chart.topbar["toggle_eqh"].value
            if self._show_eqh:
                self._eqh_drawn_ids.clear()
                self._draw_indicators()
            else:
                self._delete_and_clear(self._eqh_objects)
                self._clear_eq_markers(self._eqh_marker_ids)
                self._eqh_drawn_ids.clear()

    def _on_toggle_eql(self, _chart):
        with self._render_lock:
            self._show_eql = self.chart.topbar["toggle_eql"].value
            if self._show_eql:
                self._eql_drawn_ids.clear()
                self._draw_indicators()
            else:
                self._delete_and_clear(self._eql_objects)
                self._clear_eq_markers(self._eql_marker_ids)
                self._eql_drawn_ids.clear()

    def _on_toggle_volume(self, _chart):
        with self._render_lock:
            self._show_volume = self.chart.topbar["toggle_vol"].value
            self.chart.run_script(f'{self.chart.id}.volumeSeries.applyOptions({{visible: {"true" if self._show_volume else "false"}}})')
