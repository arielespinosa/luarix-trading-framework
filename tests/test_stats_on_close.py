# -*- coding: utf-8 -*-
"""`BacktestStats.on_close` -- un cierre por señal ("SG") cuenta como ganada
o perdida segun el signo del P&L.

Los tests de `PaperBroker(position_mode=..., fill_model=...)` que compartian
este fichero se fueron con el broker a luarix-exchange-library."""

import unittest

import pandas as pd

from luarix_trading.core.stats import BacktestStats


class StatsOnCloseTests(unittest.TestCase):
    def _stats_with_fill(self, direction: str):
        stats = BacktestStats(initial_capital=1000)
        stats.on_signal("e1", direction, pd.Timestamp("2026-01-01"))
        stats.on_fill("e1", 100.0, None, None, pd.Timestamp("2026-01-01"), 2.0, direction)
        return stats

    def test_signal_close_counts_as_win_or_loss_by_pnl_sign(self):
        stats = self._stats_with_fill("SHORT")
        stats.on_close("e1", exit_price=90.0, exit_time=pd.Timestamp("2026-01-02"))

        record = stats.trades["e1"]
        self.assertEqual((record.exit_reason, record.pnl), ("SG", 20.0))
        self.assertEqual((stats.n_trades, stats.win_rate), (1, 100.0))

        losing = self._stats_with_fill("LONG")
        losing.on_close("e1", exit_price=90.0, exit_time=pd.Timestamp("2026-01-02"))
        self.assertEqual((losing.n_trades, losing.win_rate, losing.trades["e1"].pnl), (1, 0.0, -20.0))


if __name__ == "__main__":
    unittest.main()
