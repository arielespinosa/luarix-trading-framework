"""
Standalone render test harness.
Loads CSVs, pre-computes SMC indicators, injects manual entries.
Delegates all rendering to RenderGraph.
"""

import os
import threading
import time

import numpy as np
import pandas as pd

from app.core.models.signals import Side
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.types import SMCConfig
from app.rendering.render_graph import RenderGraph
from app.contexts import Entry, EntryStatus, StrategyContext

CSV_DIR = r"D:\Trabajo\nexora-trading-framework\backtests_data\BTCUSDT"


class TestRender(RenderGraph):
    SYMBOL = "BTCUSDT"
    START_DATE = "2026-01-01"

    entry: Entry | None = None

    def __init__(self):
        ctx = StrategyContext(symbol=self.SYMBOL, capital=1000, start=pd.Timestamp.now())
        super().__init__(context=ctx, start_idx_4h=0)

    def load_from_csv(self, csv_dir=CSV_DIR):
        csv_1d = os.path.join(csv_dir, "1d.csv")
        csv_4h = os.path.join(csv_dir, "4h.csv")

        daily_df = pd.read_csv(csv_1d)
        four_h_df = pd.read_csv(csv_4h)

        for df in (daily_df, four_h_df):
            if 'Unnamed: 0' in df.columns:
                df.drop(columns='Unnamed: 0', inplace=True)
            df["date"] = pd.to_datetime(df["date"], utc=True).dt.tz_localize(None)

        self.context.daily_candle_df = daily_df
        self.context.hourly_4_candle_df = four_h_df

        start_ts = pd.Timestamp(self.START_DATE)
        self._current_idx_4h = int(np.searchsorted(four_h_df["date"], start_ts))
        if self._current_idx_4h < len(four_h_df):
            self._current_idx_1d = int(np.searchsorted(
                daily_df["date"], four_h_df.iloc[self._current_idx_4h]["date"], side="right"))

        print("Pre-computing SMC indicators on daily_df...")
        config = SMCConfig(swing_length=50, detect_fvg=False)
        result = SMCIndicator(config).run(daily_df)

        all_obs = result.swing_order_blocks + result.internal_order_blocks
        seen = set()
        self.context.order_blocks = []
        for ob in all_obs:
            if ob.mitigated:
                continue
            key = (ob.top, ob.bottom, ob.bar_index, ob.direction)
            if key not in seen:
                seen.add(key)
                self.context.order_blocks.append(ob)

        self.context.equal_highs = result.equal_highs
        self.context.equal_lows = result.equal_lows

        print(f"  {len(self.context.order_blocks)} OBs, "
              f"{len(self.context.equal_highs)} EQHs, "
              f"{len(self.context.equal_lows)} EQLs")

    def _check_entry_price(self, candle_dt):
        if self.entry is None:
            return
        if self.entry.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN):
            return

        idx = self._current_idx_4h - 1
        if idx < 0 or idx >= len(self.four_hour_df):
            return
        row = self.four_hour_df.iloc[idx]
        hi, lo = row["high"], row["low"]
        crossed = hi >= self.entry.price >= lo

        if self.entry.status == EntryStatus.NEW:
            if crossed:
                self.entry.status = EntryStatus.FILLED
                self.on_entry_filled(self.entry, candle_dt)
            else:
                self.on_entry_placed(self.entry)
        elif self.entry.status == EntryStatus.FILLED:
            if self.entry.tp_price and hi >= self.entry.tp_price:
                self.entry.status = EntryStatus.TAKED
                self.on_tp_hit(self.entry, candle_dt)
            elif self.entry.sl_price and lo <= self.entry.sl_price:
                self.entry.status = EntryStatus.STOP_lOSS_BROKEN
                self.on_sl_hit(self.entry, candle_dt)

    def run(self):
        threading.Thread(target=self.show, daemon=True).start()
        time.sleep(1)

        while self._current_idx_4h < len(self.four_hour_df):
            if not self.wait_next():
                break
            candle_dt = self.four_hour_df.iloc[self._current_idx_4h]["date"]
            self.advance_to(self._current_idx_4h)
            self._check_entry_price(candle_dt)


if __name__ == "__main__":
    graph = TestRender()
    graph.load_from_csv()

    graph.entry = Entry(
        symbol=graph.SYMBOL,
        side=Side.BUY,
        price=94600.0,
        quantity=0.001,
        start=graph.daily_candle_df.iloc[graph._current_idx_1d]["date"],
        client_order_id="test_1",
        tp_price=100000.0,
        sl_price=89500.0,
    )

    print(
        f"1d: {len(graph.daily_candle_df)} candles, "
        f"4h: {len(graph.four_hour_df)} candles\n"
        f"Start: {TestRender.START_DATE} "
        f"(1d idx={graph._current_idx_1d}, 4h idx={graph._current_idx_4h})\n"
        f"Entry: {graph.entry.price} | TP: {graph.entry.tp_price} | SL: {graph.entry.sl_price}"
    )
    graph.run()
