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


def test_on_cancel_discards_a_signal_that_never_filled():
    """Una entrada rechazada (pyramid-1, reduce_only sin posicion, expirada
    por candles_left) no debe quedar como operacion "abierta" fantasma."""
    from luarix_trading.core.stats import BacktestStats

    stats = BacktestStats(initial_capital=10_000.0)
    stats.on_signal(entry_id="rejected", direction="LONG", signal_time=pd.Timestamp("2026-01-01"))
    assert "rejected" in stats.trades

    stats.on_cancel("rejected")
    assert "rejected" not in stats.trades


def test_finish_sweeps_a_pending_signal_that_never_got_a_terminal_event():
    """`on_cancel` limpia en cuanto llega el evento de cancelacion/expiracion
    -- pero una senal puede quedar pendiente porque el backtest se quedo sin
    velas para resolverla ANTES de que el broker emitiera ese evento (p.ej.
    una stop-order `validity=next_candle` colocada en la ULTIMA vela de la
    corrida). `finish()` debe barrer esas tambien, o sobreviven para siempre
    como una posicion "abierta" fantasma -- bug real encontrado validando
    Parabolic SAR contra TradingView ("Total open trades" daba 2 en vez de 1)."""
    from luarix_trading.core.stats import BacktestStats

    stats = BacktestStats(initial_capital=10_000.0)
    stats.on_signal(entry_id="never_resolved", direction="LONG", signal_time=pd.Timestamp("2026-01-01"))
    stats.on_signal(entry_id="filled", direction="LONG", signal_time=pd.Timestamp("2026-01-01"))
    stats.on_fill(entry_id="filled", fill_price=100.0, tp_price=None, sl_price=None,
                  fill_time=pd.Timestamp("2026-01-01"), quantity=1.0, direction="LONG")

    stats.finish(end_time=pd.Timestamp("2026-01-02"))

    assert "never_resolved" not in stats.trades
    assert "filled" in stats.trades


def test_on_cancel_does_not_touch_an_entry_that_already_filled():
    """Un cancel que llegue (por lo que sea) despues de un fill real no debe
    borrar una posicion de verdad."""
    from luarix_trading.core.stats import BacktestStats

    stats = BacktestStats(initial_capital=10_000.0)
    stats.on_signal(entry_id="e1", direction="LONG", signal_time=pd.Timestamp("2026-01-01"))
    stats.on_fill(entry_id="e1", fill_price=100.0, tp_price=None, sl_price=None,
                  fill_time=pd.Timestamp("2026-01-01"), quantity=1.0, direction="LONG")

    stats.on_cancel("e1")
    assert "e1" in stats.trades


def test_stop_loss_hit_in_profit_counts_as_a_win_and_in_loss_as_a_loss():
    """Un trailing stop salta casi siempre en beneficio: TradingView lo cuenta como ganadora."""
    from datetime import datetime, timedelta

    from luarix_trading.core.stats import BacktestStats

    stats = BacktestStats(initial_capital=10_000.0)
    start = datetime(2026, 1, 1)
    for entry_id, exit_price in (("trailing", 110.0), ("stop", 95.0)):
        stats.on_signal(entry_id=entry_id, direction="LONG", signal_time=start)
        stats.on_fill(entry_id=entry_id, fill_price=100.0, tp_price=None, sl_price=None, fill_time=start,
                      quantity=1.0, direction="LONG")
        stats.on_sl_hit(entry_id=entry_id, exit_price=exit_price, exit_time=start + timedelta(hours=1))

    assert stats.n_trades == 2
    assert stats.win_rate == 50.0
    assert stats.trades["trailing"].exit_reason == "SL"

