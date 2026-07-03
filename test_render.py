import threading
import time

import numpy as np
import pandas as pd
from lightweight_charts import Chart

from app.core.models.signals import Side
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.types import SMCConfig
from contexts import Entry, EntryStatus

# ── Rutas de los CSVs ──────────────────────────────────────────────────────
CSV_DIR = r"D:\Trabajo\nexora-trading-framework\backtests_data\BTCUSDT"
CSV_1D = f"{CSV_DIR}\\1d.csv"
CSV_4H = f"{CSV_DIR}\\4h.csv"


def get_active_indicators(df: pd.DataFrame) -> dict:
    """
    Ejecuta SMCIndicator sobre el df y devuelve:
        order_blocks  → list[OrderBlock]
        equal_highs   → list[EqualLevel]
        equal_lows    → list[EqualLevel]
    El df debe tener columnas: open, high, low, close (case-insensitive).
    Si tiene columna 'time' en lugar de 'date', la renombra internamente.
    """
    if "date" not in df.columns and "time" in df.columns:
        df = df.rename(columns={"time": "date"})
    config = SMCConfig(swing_length=50, detect_fvg=False)
    result = SMCIndicator(config).run(df)
    all_obs = result.swing_order_blocks + result.internal_order_blocks
    seen = set()
    unique_obs = []
    for ob in all_obs:
        if ob.mitigated:
            continue
        key = (ob.top, ob.bottom, ob.bar_index, ob.direction)
        if key not in seen:
            seen.add(key)
            unique_obs.append(ob)
    return {
        "order_blocks": unique_obs,
        "equal_highs": result.equal_highs,
        "equal_lows": result.equal_lows,
    }


class Render:
    SYMBOL = "BTCUSDT"
    WIDTH = 1400
    HEIGHT = 800
    START_DATE = "2026-01-01"
    PLAY_INTERVAL = 0.2

    chart: Chart | None = None
    daily_candle_df: pd.DataFrame | None = None
    four_hour_df: pd.DataFrame | None = None

    _current_tf = "1d"
    _current_idx_1d = 0
    _current_idx_4h = 0
    _playing = False
    _ob_objects: list = []
    _eqh_objects: list = []
    _eql_objects: list = []
    _eqh_drawn_ids: set = set()
    _eql_drawn_ids: set = set()
    _show_ob = True
    _show_eqh = False
    _show_eql = False
    _indicators_cache: dict | None = None
    _trades: dict = {}
    entry: Entry | None = None

    # ── Carga de datos ──────────────────────────────────────────────────────
    def load_from_csv(self):
        self.daily_candle_df = self._load_candle_csv(CSV_1D)
        self.four_hour_df = self._load_candle_csv(CSV_4H)

        start = pd.Timestamp(self.START_DATE)
        self._current_idx_4h = self._candle_idx(self.four_hour_df, start)
        fourh_start = self.four_hour_df.iloc[self._current_idx_4h]["time"]
        self._current_idx_1d = self._candle_idx(self.daily_candle_df, fourh_start, side="right")

        print("Pre-computando indicadores sobre 1d...")
        self._indicators_cache = get_active_indicators(self.daily_candle_df)
        print(f'  {len(self._indicators_cache["order_blocks"])} OBs, '
              f'{len(self._indicators_cache["equal_highs"])} EQHs, '
              f'{len(self._indicators_cache["equal_lows"])} EQLs')

    @staticmethod
    def _load_candle_csv(fpath: str) -> pd.DataFrame:
        df = pd.read_csv(fpath)
        df["date"] = pd.to_datetime(df["date"], utc=True).dt.tz_localize(None)
        df = df.rename(columns={"date": "time"})
        cols = ["time", "open", "high", "low", "close"]
        if "volume" in df.columns:
            cols.append("volume")
        return df[cols]

    @staticmethod
    def _candle_idx(df: pd.DataFrame, target_time: pd.Timestamp, side: str = "left") -> int:
        return int(np.searchsorted(df["time"], target_time, side=side))

    @staticmethod
    def _candle_to_bar(row):
        return {
            "time": row["time"],
            "open": row["open"],
            "high": row["high"],
            "low": row["low"],
            "close": row["close"],
            "volume": row["volume"],
        }

    # ── Selectores de TF ────────────────────────────────────────────────────
    def get_active_df(self):
        if self._current_tf == "4h":
            return self.four_hour_df
        else:
            return self.daily_candle_df

    def get_active_idx(self):
        if self._current_tf == "4h":
            return self._current_idx_4h
        else:
            return self._current_idx_1d

    # ── Topbar ──────────────────────────────────────────────────────────────
    def _update_info(self):
        idx = self.get_active_idx()
        df = self.get_active_df()
        total = len(df)
        dt = df.iloc[idx - 1]["time"].strftime("%Y-%m-%d") if idx > 0 else "-"
        self.chart.topbar["info"].set(f"{dt}  {idx}/{total}")

    # ── Botones de TF ───────────────────────────────────────────────────────
    def _switch_tf(self, tf: str):
        if tf == self._current_tf:
            return

        self._current_tf = tf
        self.chart.topbar["tf_1d"].set("[1d]" if tf == "1d" else "1d")
        self.chart.topbar["tf_4h"].set("[4h]" if tf == "4h" else "4h")

        # Borrar líneas (tienen .delete())
        self._delete_and_clear(self._ob_objects)
        self._delete_and_clear(self._eqh_objects)
        self._delete_and_clear(self._eql_objects)
        self._eqh_drawn_ids.clear()
        self._eql_drawn_ids.clear()
        # Borrar líneas de trades
        for td in self._trades.values():
            for key in ("limit", "tp", "sl"):
                if td.get(key):
                    try: td[key].delete()
                    except Exception: pass
                    td[key] = None
            td["markers"] = []
        # Purgar TODOS los markers del chart (IDs almacenados en chart.markers)
        self.chart.markers.clear()
        self.chart._update_markers()

        df = self.get_active_df()
        self.chart.set(df.iloc[: self.get_active_idx()])
        self._redraw_trades()
        self._draw_indicators()
        self._update_info()

    # ── Play ────────────────────────────────────────────────────────────────
    def _on_play(self, _chart):
        self._playing = not self._playing
        if self._playing:
            threading.Thread(target=self._play_loop, daemon=True).start()

    def _play_loop(self):
        while self._playing:
            if self._current_idx_4h >= len(self.four_hour_df):
                self._playing = False
                break

            row_4h = self.four_hour_df.iloc[self._current_idx_4h]
            old_idx_1d = self._current_idx_1d
            self._current_idx_1d = self._candle_idx(self.daily_candle_df, row_4h["time"], side="right")

            if self._current_tf == "4h":
                self.chart.update(pd.Series(self._candle_to_bar(row_4h)))
            elif self._current_tf == "1d" and self._current_idx_1d > old_idx_1d:
                row_1d = self.daily_candle_df.iloc[self._current_idx_1d - 1]
                self.chart.update(pd.Series(self._candle_to_bar(row_1d)))

            self._current_idx_4h += 1
            self._update_info()
            self._draw_indicators()
            self._check_entry_price()
            time.sleep(self.PLAY_INTERVAL)

        self._playing = False
        if self.chart:
            try:
                self.chart.topbar["play"].value = False
            except Exception:
                pass

    # ── Dibujando Indicadores del SMCIndicator ──────────────────────────────
    def _draw_indicators(self):
        idx = self._current_idx_1d
        if idx <= 0:
            return
        now = self.daily_candle_df.iloc[idx - 1]["time"]

        # ── OrderBlocks ────────────────────────────────────────────────────
        if self._show_ob:
            self._delete_and_clear(self._ob_objects)

            for ob in self._indicators_cache["order_blocks"]:
                if ob.bar_index >= idx:
                    continue

                if ob.direction == 1:
                    border = "#3179f5"
                    fill = "rgba(49,121,245,0.20)"
                else:
                    border = "#f77c80"
                    fill = "rgba(247,124,128,0.20)"

                obj = self.draw_box(
                    start_time=ob.timestamp,
                    start_value=ob.bottom,
                    end_time=now,
                    end_value=ob.top,
                    color=border,
                    fill_color=fill,
                )
                if obj:
                    self._ob_objects.append(obj)

        # ── Equal Highs ────────────────────────────────────────────────────
        if self._show_eqh:
            for eqh in self._indicators_cache["equal_highs"]:
                if eqh.second_index >= idx:
                    continue
                eid = f"eh_{eqh.first_index}_{eqh.second_index}_{eqh.price}"
                if eid in self._eqh_drawn_ids:
                    continue
                self._eqh_drawn_ids.add(eid)
                t1 = eqh.first_time or self._bar_dt(eqh.first_index)
                t2 = eqh.second_time or self._bar_dt(eqh.second_index)
                if t1 is not None and t2 is not None:
                    objs = self.draw_eqh(eqh.price, t1, t2)
                    if objs:
                        self._eqh_objects.extend(objs)

        # ── Equal Lows ─────────────────────────────────────────────────────
        if self._show_eql:
            for eql in self._indicators_cache["equal_lows"]:
                if eql.second_index >= idx:
                    continue
                eid = f"el_{eql.first_index}_{eql.second_index}_{eql.price}"
                if eid in self._eql_drawn_ids:
                    continue
                self._eql_drawn_ids.add(eid)
                t1 = eql.first_time or self._bar_dt(eql.first_index)
                t2 = eql.second_time or self._bar_dt(eql.second_index)
                if t1 is not None and t2 is not None:
                    objs = self.draw_eql(eql.price, t1, t2)
                    if objs:
                        self._eql_objects.extend(objs)

    def _delete_and_clear(self, obj_list: list):
        for obj in obj_list:
            try:
                obj.delete()
            except Exception:
                pass
        obj_list.clear()

    # ── Toggles de visibilidad ──────────────────────────────────────────────
    def _on_toggle_ob(self, _chart):
        self._show_ob = self.chart.topbar["toggle_ob"].value
        if self._show_ob:
            self._draw_indicators()
        else:
            self._delete_and_clear(self._ob_objects)

    def _on_toggle_eqh(self, _chart):
        self._show_eqh = self.chart.topbar["toggle_eqh"].value
        if self._show_eqh:
            self._eqh_drawn_ids.clear()
            self._draw_indicators()
        else:
            self._delete_and_clear(self._eqh_objects)
            self._eqh_drawn_ids.clear()

    def _on_toggle_eql(self, _chart):
        self._show_eql = self.chart.topbar["toggle_eql"].value
        if self._show_eql:
            self._eql_drawn_ids.clear()
            self._draw_indicators()
        else:
            self._delete_and_clear(self._eql_objects)
            self._eql_drawn_ids.clear()

    # ── Utilidades de tiempo ───────────────────────────────────────────
    def _bar_dt(self, idx: int):
        if self.daily_candle_df is None or idx < 0 or idx >= len(self.daily_candle_df):
            return None
        return self.daily_candle_df.iloc[idx]["time"]

    # ── Dibujado de Lineas ─────────────────────────────────────────────
    def draw_eql(self, price, first_time, second_time):
        if not self.chart:
            return []
        line = self.chart.trend_line(
            start_time=first_time, start_value=price,
            end_time=second_time, end_value=price,
            line_color="#7CFC00", width=2, style="solid",
        )
        marker = self.chart.marker(time=second_time, position="below", shape="arrow_up", color="#7CFC00", text=" EQL")
        return [line, marker]

    def draw_eqh(self, price, first_time, second_time):
        if not self.chart:
            return []
        line = self.chart.trend_line(
            start_time=first_time, start_value=price,
            end_time=second_time, end_value=price,
            line_color="#FF6347", width=2, style="solid",
        )
        marker = self.chart.marker(time=second_time, position="above", shape="arrow_down", color="#FF6347", text=" EQH")
        return [line, marker]

    def draw_trend_line(self, start_time, start_value, end_time, end_value, color="#ffffff", width=2, style="solid"):
        if not self.chart:
            return None
        return self.chart.trend_line(start_time, start_value, end_time, end_value, line_color=color, width=width, style=style)

    def draw_box(self, start_time, start_value, end_time, end_value, color, fill_color, width=1):
        if not self.chart:
            return None
        return self.chart.box(start_time, start_value, end_time, end_value, color=color, fill_color=fill_color, width=width)

    def draw_marker(self, time, position="above", shape="circle", color="#ffffff", text=""):
        if not self.chart:
            return None
        return self.chart.marker(time=time, position=position, shape=shape, color=color, text=text)

    # ── Dibujado de Entradas ────────────────────────────────────────────────
    def draw_pending_entry(self, entry: Entry):
        line = self.chart.horizontal_line(
            entry.price, color="#64B5F6", width=1, style="dashed",
            text=f"LMT {entry.client_order_id} ${entry.price:.2f}", axis_label_visible=True,
        )
        self._trades[entry.client_order_id] = {
            "entry": entry,
            "limit": line, "tp": None, "sl": None, "markers": [],
            "fill_time": None, "tp_time": None, "sl_time": None,
        }
        return line

    def draw_fill_entry(self, entry: Entry, candle_time):
        eid = entry.client_order_id
        td = self._trades.get(eid, {})
        td.setdefault("entry", entry)
        td.setdefault("markers", [])
        if td.get("limit"):
            try: td["limit"].delete()
            except Exception: pass
        marker = self.chart.marker(
            time=candle_time, position="below", shape="circle", color="#00BCD4",
            text=f"FILL ${entry.price:.2f}",
        )
        tp_line = self.chart.horizontal_line(
            entry.tp_price, color="#089981", width=1, style="dashed",
            text=f"TP_{eid}_${entry.tp_price:.2f}", axis_label_visible=True,
        ) if entry.tp_price else None
        sl_line = self.chart.horizontal_line(
            entry.sl_price, color="#F44336", width=1, style="dashed",
            text=f"SL_{eid}_${entry.sl_price:.2f}", axis_label_visible=True,
        ) if entry.sl_price else None
        td.update({"limit": None, "tp": tp_line, "sl": sl_line, "fill_time": candle_time})
        td["markers"] = td.get("markers", []) + [marker]
        self._trades[eid] = td

    def draw_tp_hit(self, entry: Entry, candle_time):
        eid = entry.client_order_id
        td = self._trades.get(eid, {})
        td.setdefault("markers", [])
        for key in ("tp", "sl"):
            if td.get(key):
                try: td[key].delete()
                except Exception: pass
        marker = self.chart.marker(
            time=candle_time, position="above", shape="arrow_up", color="#089981",
            text=f"TP_${entry.tp_price:.2f}",
        )
        td["markers"].append(marker)
        td["tp"] = td["sl"] = None
        td["tp_time"] = candle_time

    def draw_sl_hit(self, entry: Entry, candle_time):
        eid = entry.client_order_id
        td = self._trades.get(eid, {})
        td.setdefault("markers", [])
        for key in ("tp", "sl"):
            if td.get(key):
                try: td[key].delete()
                except Exception: pass
        marker = self.chart.marker(
            time=candle_time, position="below", shape="arrow_down", color="#F44336",
            text=f"SL_${entry.sl_price:.2f}",
        )
        td["markers"].append(marker)
        td["tp"] = td["sl"] = None
        td["sl_time"] = candle_time

    def _check_entry_price(self):
        if self.entry is None:
            return
        if self.entry.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN):
            return
        if self._current_idx_4h <= 0 or self._current_idx_4h > len(self.four_hour_df):
            return
        row = self.four_hour_df.iloc[self._current_idx_4h - 1]
        hi, lo, t = row["high"], row["low"], row["time"]

        crossed = hi >= self.entry.price >= lo

        if self.entry.status == EntryStatus.WAITING:
            if crossed:
                self.entry.status = EntryStatus.FILLED
                self.draw_fill_entry(self.entry, t)
            else:
                self.draw_pending_entry(self.entry)
                self.entry.status = EntryStatus.STARTED
            return

        if self.entry.status == EntryStatus.STARTED and crossed:
            self.entry.status = EntryStatus.FILLED
            self.draw_fill_entry(self.entry, t)
            return

        if self.entry.status == EntryStatus.FILLED:
            if self.entry.tp_price and hi >= self.entry.tp_price:
                self.entry.status = EntryStatus.TAKED
                self.draw_tp_hit(self.entry, t)
            elif self.entry.sl_price and lo <= self.entry.sl_price:
                self.entry.status = EntryStatus.STOP_lOSS_BROKEN
                self.draw_sl_hit(self.entry, t)

    def _redraw_trades(self):
        df = self.get_active_df()
        for eid, td in list(self._trades.items()):
            entry = td.get("entry")
            if entry is None:
                continue

            if entry.status in (EntryStatus.WAITING, EntryStatus.STARTED):
                line = self.chart.horizontal_line(
                    entry.price, color="#64B5F6", width=1, style="dashed",
                    text=f"LMT {eid} ${entry.price:.2f}", axis_label_visible=True,
                )
                td["limit"] = line

            elif entry.status == EntryStatus.FILLED:
                idx = self._candle_idx(df, td["fill_time"], side="right") - 1 if td["fill_time"] else -1
                ct = df.iloc[idx]["time"] if 0 <= idx < len(df) else None
                if ct is not None:
                    td["markers"].append(
                        self.chart.marker(time=ct, position="below", shape="circle",
                                          color="#00BCD4", text=f"FILL ${entry.price:.2f}")
                    )
                tp_line = self.chart.horizontal_line(
                    entry.tp_price, color="#089981", width=1, style="dashed",
                    text=f"TP_{eid}_${entry.tp_price:.2f}", axis_label_visible=True,
                ) if entry.tp_price else None
                sl_line = self.chart.horizontal_line(
                    entry.sl_price, color="#F44336", width=1, style="dashed",
                    text=f"SL_{eid}_${entry.sl_price:.2f}", axis_label_visible=True,
                ) if entry.sl_price else None
                td["tp"] = tp_line
                td["sl"] = sl_line

            elif entry.status == EntryStatus.TAKED:
                idx_fill = self._candle_idx(df, td["fill_time"], side="right") - 1 if td["fill_time"] else -1
                idx_tp = self._candle_idx(df, td["tp_time"], side="right") - 1 if td["tp_time"] else -1
                if 0 <= idx_fill < len(df):
                    td["markers"].append(
                        self.chart.marker(time=df.iloc[idx_fill]["time"], position="below",
                                          shape="circle", color="#00BCD4", text=f"FILL ${entry.price:.2f}")
                    )
                if 0 <= idx_tp < len(df):
                    td["markers"].append(
                        self.chart.marker(time=df.iloc[idx_tp]["time"], position="above",
                                          shape="arrow_up", color="#089981", text=f"TP_${entry.tp_price:.2f}")
                    )

            elif entry.status == EntryStatus.STOP_lOSS_BROKEN:
                idx_fill = self._candle_idx(df, td["fill_time"], side="right") - 1 if td["fill_time"] else -1
                idx_sl = self._candle_idx(df, td["sl_time"], side="right") - 1 if td["sl_time"] else -1
                if 0 <= idx_fill < len(df):
                    td["markers"].append(
                        self.chart.marker(time=df.iloc[idx_fill]["time"], position="below",
                                          shape="circle", color="#00BCD4", text=f"FILL ${entry.price:.2f}")
                    )
                if 0 <= idx_sl < len(df):
                    td["markers"].append(
                        self.chart.marker(time=df.iloc[idx_sl]["time"], position="below",
                                          shape="arrow_down", color="#F44336", text=f"SL_${entry.sl_price:.2f}")
                    )

    def _cleanup_trades(self):
        for td in self._trades.values():
            for key in ("limit", "tp", "sl"):
                if td.get(key):
                    try: td[key].delete()
                    except Exception: pass
            for m in td.get("markers", []):
                self.chart.markers.pop(m, None)
        self.chart._update_markers()
        self._trades.clear()

    # ── Dibujado ────────────────────────────────────────────────────────────
    def draw_graph(self):
        self.chart = Chart(width=self.WIDTH, height=self.HEIGHT)

        self.chart.topbar.textbox("symbol", f"Symbol: {self.SYMBOL}")
        self.chart.topbar.textbox("info", f"0/{len(self.get_active_df())}")
        self.chart.topbar.button("tf_1d", "[1d]", func=lambda c: self._switch_tf("1d"))
        self.chart.topbar.button("tf_4h", "4h", func=lambda c: self._switch_tf("4h"))
        self.chart.topbar.button("play", "Play", toggle=True, func=self._on_play, align="right")
        self.chart.topbar.button("toggle_ob", "OB", toggle=True, func=self._on_toggle_ob, align="right")
        self.chart.topbar.button("toggle_eqh", "EQH", toggle=True, func=self._on_toggle_eqh, align="right")
        self.chart.topbar.button("toggle_eql", "EQL", toggle=True, func=self._on_toggle_eql, align="right")

        df = self.get_active_df()
        self.chart.set(df.iloc[: self.get_active_idx()])
        self.chart.topbar["toggle_ob"].value = True
        self._draw_indicators()
        self._update_info()
        self.chart.show(block=True)


if __name__ == "__main__":
    graph = Render()
    graph.load_from_csv()

    # --- Entry de prueba ----------------------------------------------------
    graph.entry = Entry(
        symbol=graph.SYMBOL,
        side=Side.BUY,
        price=94600.0,
        quantity=0.001,
        start=graph.daily_candle_df.iloc[graph._current_idx_1d]["time"],
        client_order_id="test_1",
        tp_price=100000.0,
        sl_price=89500.0,
    )

    print(
        f"1d: {len(graph.daily_candle_df)} velas, "
        f"4h: {len(graph.four_hour_df)} velas\n"
        f"Inicio: {Render.START_DATE} "
        f"(idx 1d={graph._current_idx_1d}, idx 4h={graph._current_idx_4h})\n"
        f"Entry: {graph.entry.price} | TP: {graph.entry.tp_price} | SL: {graph.entry.sl_price}"
    )
    graph.draw_graph()
