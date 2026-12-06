from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby

#: Duración de UNA vela por timeframe -- para convertir `hold_duration` (un
#: timedelta) a "velas" (`avg_bars_in_trades`/etc.) y para la comparación
#: contra TradingView, que reporta esas métricas en velas, no en tiempo.
#: "1M" es una aproximación (30 días, no calendario exacto).
_TIMEFRAME_DURATIONS: dict[str, timedelta] = {
    "1s": timedelta(seconds=1), "1m": timedelta(minutes=1), "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5), "15m": timedelta(minutes=15), "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1), "2h": timedelta(hours=2), "4h": timedelta(hours=4),
    "6h": timedelta(hours=6), "8h": timedelta(hours=8), "12h": timedelta(hours=12),
    "1d": timedelta(days=1), "3d": timedelta(days=3), "1w": timedelta(weeks=1),
    "1M": timedelta(days=30),
}


@dataclass
class TradeRecord:
    entry_id: str
    direction: str
    signal_time: datetime
    fill_time: datetime | None = None
    fill_price: float | None = None
    tp_price: float | None = None
    sl_price: float | None = None
    quantity: float | None = None
    exit_time: datetime | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    pnl: float | None = None
    pnl_pct: float | None = None
    hold_duration: timedelta | None = None


class BacktestStats:
    def __init__(self, initial_capital: float, symbol: str = "",
                 start_time: datetime | None = None,
                 risk_free_rate: float = 0.02, timeframe: str | None = None):
        self.symbol = symbol
        self.initial_capital = initial_capital
        self.capital = initial_capital
        self.peak_capital = initial_capital
        self.start_time = start_time or datetime.now()
        # Para Sharpe/Sortino (retorno mensual) y avg_bars_in_trades --
        # default igual al de TradingView (`strategy()`'s `risk_free_rate`,
        # 2% anual). `timeframe=None` deja avg_bars_in_trades en 0 (no hay
        # con qué convertir duración a velas).
        self.risk_free_rate = risk_free_rate
        self.timeframe = timeframe
        self.end_time: datetime | None = None
        self._last_candle_time: datetime | None = None
        self._wall_clock_start = datetime.now()
        self.processing_time_seconds: float = 0.0

        self.trades: dict[str, TradeRecord] = {}
        self._active: dict[str, TradeRecord] = {}
        self._exposure_start: datetime | None = None
        self.total_exposure = timedelta()
        self.equity_curve: list[tuple[datetime, float]] = []

        self._wins: list[float] = []
        self._losses: list[float] = []
        self._trade_sequence: list[str] = []
        self._long_trades: list[float] = []
        self._short_trades: list[float] = []

    # --- Eventos ------------------------------------------------------------

    def on_signal(self, entry_id: str, direction: str, signal_time: datetime):
        self.trades.setdefault(
            entry_id,
            TradeRecord(entry_id=entry_id, direction=direction,
                        signal_time=signal_time),
        )

    def on_cancel(self, entry_id: str):
        """La orden de entrada que `on_signal` registró se canceló/expiró/
        rechazó SIN llegar a llenar -- pyramid-1 (`position_mode="single"`),
        `reduce_only` sin posición que cerrar, o `candles_left` agotado (ver
        `PaperBroker._expire_orders_out_of_candles`/`ParsedExecutionReport.
        is_rejected_entry` en luarix-exchange-library). Sin esto, ese
        registro se queda en `self.trades` para siempre con `fill_time=None`,
        y `_persist_results` lo escribe como una operación "abierta" fantasma
        que nunca existió de verdad -- no afecta a `n_trades`/win rate (esos
        solo cuentan lo que pasa por `_close()`), pero sí contamina la lista
        de operaciones/posiciones abiertas. Si la entrada YA llenó (no
        debería llegar un cancel después de eso, pero por si acaso) no se
        toca -- esto es solo para limpiar una señal que nunca se volvió
        posición real."""
        rec = self.trades.get(entry_id)
        if rec is not None and rec.fill_time is None:
            del self.trades[entry_id]

    def on_fill(self, entry_id: str, fill_price: float,
                tp_price: float, sl_price: float,
                fill_time: datetime, quantity: float, direction: str):
        rec = self.trades.get(entry_id)
        if rec is None:
            return
        rec.fill_price = fill_price
        rec.fill_time = fill_time
        rec.tp_price = tp_price
        rec.sl_price = sl_price
        rec.quantity = quantity
        self._active[entry_id] = rec
        if len(self._active) == 1:
            self._exposure_start = fill_time

    def on_tp_hit(self, entry_id: str, exit_price: float,
                  exit_time: datetime, pnl: float | None = None):
        self._close(entry_id, exit_price, exit_time, "TP", pnl=pnl)

    def on_sl_hit(self, entry_id: str, exit_price: float,
                  exit_time: datetime, pnl: float | None = None):
        self._close(entry_id, exit_price, exit_time, "SL", pnl=pnl)

    def on_close(self, entry_id: str, exit_price: float,
                 exit_time: datetime, reason: str = "SG", pnl: float | None = None):
        """Cierre que no es ni TP ni SL: la posición la cerró una señal
        (reversión o `reduce_only` en `PaperBroker(position_mode="single")`).
        Ganadora o perdedora según el signo del PnL."""
        self._close(entry_id, exit_price, exit_time, reason, pnl=pnl)

    def update_capital(self, capital: float, timestamp: datetime | None = None):
        if timestamp is not None:
            self._last_candle_time = timestamp
        self.capital = capital
        self.equity_curve.append((timestamp or datetime.now(), capital))
        if capital > self.peak_capital:
            self.peak_capital = capital

    def finish(self, end_time: datetime | None = None):
        self.end_time = end_time or self._last_candle_time or datetime.now()
        self.processing_time_seconds = (datetime.now() - self._wall_clock_start).total_seconds()
        if self._exposure_start is not None:
            self.total_exposure += self.end_time - self._exposure_start
            self._exposure_start = None
        # Barrido final de señales que quedaron pendientes SIN resolver --
        # distinto de `on_cancel` (que limpia en cuanto llega el evento de
        # cancelación/expiración): una señal puede quedar "viva" porque el
        # backtest se quedó sin velas para resolverla ANTES de que el
        # broker emitiera ese evento (p.ej. una stop-order `validity=
        # next_candle` colocada en la ÚLTIMA vela de la corrida -- nunca
        # hay una vela siguiente que la haga expirar). Sin esto, ese
        # registro sobrevive para siempre con `fill_time=None` y
        # `_persist_results` lo escribe como una posición "abierta"
        # fantasma que nunca existió -- confirmado en una corrida real
        # (Parabolic SAR contra TradingView: "Total open trades" daba 2 en
        # vez de 1).
        for entry_id in [eid for eid, rec in self.trades.items() if rec.fill_time is None]:
            del self.trades[entry_id]

    # --- Metricas derivadas -------------------------------------------------

    def _calc_pnl(self, rec: TradeRecord, exit_price: float) -> float:
        if rec.fill_price is None or rec.quantity is None:
            return 0.0
        if rec.direction == "LONG":
            return (exit_price - rec.fill_price) * rec.quantity
        return (rec.fill_price - exit_price) * rec.quantity

    def _close(self, entry_id: str, exit_price: float,
               exit_time: datetime, reason: str, pnl: float | None = None):
        rec = self._active.pop(entry_id, None) or self.trades.get(entry_id)
        if rec is None:
            return
        rec.exit_price = exit_price
        rec.exit_time = exit_time
        rec.exit_reason = reason
        if rec.fill_time:
            rec.hold_duration = exit_time - rec.fill_time
        rec.pnl = self._calc_pnl(rec, exit_price) if pnl is None else pnl
        if rec.fill_price and rec.quantity:
            cost = rec.fill_price * rec.quantity
            rec.pnl_pct = (rec.pnl / cost * 100) if cost else 0.0
        if reason == "TP":
            outcome = "W"
        else:
            # Un SL se juzga por su PnL, como una señal: el de un OCO clásico
            # queda en pérdida, pero un trailing stop (`PositionExit`) salta
            # casi siempre en beneficio, y TradingView lo cuenta como ganadora.
            outcome = "W" if rec.pnl > 0 else "L"
        self._trade_sequence.append(outcome)
        if outcome == "W":
            self._wins.append(rec.pnl)
        else:
            self._losses.append(rec.pnl)
        if rec.direction == "LONG":
            self._long_trades.append((outcome, rec.pnl))
        else:
            self._short_trades.append((outcome, rec.pnl))
        if not self._active and self._exposure_start is not None:
            self.total_exposure += exit_time - self._exposure_start
            self._exposure_start = None

    @property
    def total_pnl(self) -> float:
        return self.capital - self.initial_capital

    @property
    def total_pnl_pct(self) -> float:
        if self.initial_capital == 0:
            return 0.0
        return self.total_pnl / self.initial_capital * 100

    @property
    def n_tp(self) -> int:
        return len(self._wins)

    @property
    def n_sl(self) -> int:
        return len(self._losses)

    @property
    def n_trades(self) -> int:
        return self.n_tp + self.n_sl

    @property
    def win_rate(self) -> float:
        return (self.n_tp / self.n_trades * 100) if self.n_trades > 0 else 0.0

    @property
    def avg_win(self) -> float:
        return sum(self._wins) / len(self._wins) if self._wins else 0.0

    @property
    def avg_loss(self) -> float:
        return sum(self._losses) / len(self._losses) if self._losses else 0.0

    @property
    def gross_profit(self) -> float:
        return sum(w for w in self._wins if w > 0)

    @property
    def gross_loss(self) -> float:
        return abs(sum(l for l in self._losses if l < 0))

    @property
    def profit_factor(self) -> float:
        return self.gross_profit / self.gross_loss if self.gross_loss > 0 else float("inf")

    @property
    def expectancy(self) -> float:
        return self.total_pnl / self.n_trades if self.n_trades > 0 else 0.0

    @property
    def max_drawdown(self) -> float:
        if not self.equity_curve:
            return 0.0
        peak = self.equity_curve[0][1]
        max_dd = 0.0
        for _, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = peak - eq
            if dd > max_dd:
                max_dd = dd
        return max_dd

    @property
    def max_drawdown_pct(self) -> float:
        """`max_t (pico_t - eq_t) / pico_t`, con el pico VIGENTE en cada punto.

        Antes era `max_drawdown / peak_capital`: el peor drawdown en dolares
        dividido entre el pico GLOBAL de la curva. Eso **subestimaba el
        riesgo** siempre que el maximo global llegara despues de la peor
        caida, que es lo normal en una estrategia que gana. Sobre la curva
        `100 -> 150 -> 75 -> 200 -> 150` reportaba 37,5 % (75/200) donde el
        estandar son 50 % (75/150).

        Y no basta con cambiar el denominador: el peor drawdown en DOLARES y
        el peor en PORCENTAJE pueden ser tramos distintos (`100 -> 50` es el
        50 % y 50 dolares; `1000 -> 900` es el 10 % y 100 dolares), asi que
        esta metrica necesita su propio recorrido y no puede derivarse de
        `max_drawdown`. Ver `tests/test_stats_drawdown.py`.
        """
        if not self.equity_curve:
            return 0.0
        peak = self.equity_curve[0][1]
        worst = 0.0
        for _, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            if peak:
                worst = max(worst, (peak - eq) / peak)
        return worst * 100

    @property
    def backtest_duration(self) -> timedelta:
        end = self.end_time or datetime.now()
        return end - self.start_time

    @property
    def _trade_pnl_sum(self) -> float:
        return sum(t.pnl or 0 for t in self.trades.values())

    @property
    def total_fees(self) -> float:
        return self._trade_pnl_sum - self.total_pnl

    @property
    def total_fees_abs(self) -> float:
        return abs(self.total_fees)

    @property
    def avg_hold_time(self) -> timedelta:
        holds = [t.hold_duration for t in self.trades.values()
                 if t.hold_duration is not None]
        if not holds:
            return timedelta()
        return sum(holds, timedelta()) / len(holds)

    @property
    def final_capital(self) -> float:
        return self.capital

    # --- Nuevas metricas ----------------------------------------------------

    @property
    def long_trades(self) -> int:
        return len(self._long_trades)

    @property
    def short_trades(self) -> int:
        return len(self._short_trades)

    @property
    def long_wins(self) -> int:
        return sum(1 for o, _ in self._long_trades if o == "W")

    @property
    def short_wins(self) -> int:
        return sum(1 for o, _ in self._short_trades if o == "W")

    @property
    def long_win_rate(self) -> float:
        return (self.long_wins / self.long_trades * 100) if self.long_trades else 0.0

    @property
    def short_win_rate(self) -> float:
        return (self.short_wins / self.short_trades * 100) if self.short_trades else 0.0

    @property
    def largest_win(self) -> float:
        return max(self._wins) if self._wins else 0.0

    @property
    def largest_loss(self) -> float:
        return min(self._losses) if self._losses else 0.0

    @property
    def avg_trade(self) -> float:
        return self.total_pnl / self.n_trades if self.n_trades else 0.0

    @property
    def max_consecutive_wins(self) -> int:
        if not self._trade_sequence:
            return 0
        return max(
            (len(list(g)) for v, g in groupby(self._trade_sequence) if v == "W"),
            default=0,
        )

    @property
    def max_consecutive_losses(self) -> int:
        if not self._trade_sequence:
            return 0
        return max(
            (len(list(g)) for v, g in groupby(self._trade_sequence) if v == "L"),
            default=0,
        )

    @property
    def best_run(self) -> float:
        """Suma acumulada de la mejor racha ganadora consecutiva."""
        return self._best_worst_runs()[0]

    @property
    def worst_run(self) -> float:
        """Suma acumulada de la peor racha perdedora consecutiva."""
        return self._best_worst_runs()[1]

    def _best_worst_runs(self) -> tuple[float, float]:
        seq = self._trade_sequence
        pnls = list(self._pnls_in_order())
        if not seq:
            return 0.0, 0.0
        best = worst = 0.0
        cur_best = cur_worst = 0.0
        for outcome, pnl in zip(seq, pnls):
            if outcome == "W":
                cur_best += pnl
                cur_worst = 0.0
                if cur_best > best:
                    best = cur_best
            else:
                cur_worst += pnl
                cur_best = 0.0
                if cur_worst < worst:
                    worst = cur_worst
        return best, worst

    def _pnls_in_order(self) -> list[float]:
        """Devuelve los PnL en el orden en que se cerraron los trades."""
        result = []
        wins_it = iter(self._wins)
        losses_it = iter(self._losses)
        for outcome in self._trade_sequence:
            if outcome == "W":
                result.append(next(wins_it))
            else:
                result.append(next(losses_it))
        return result

    @property
    def longest_trade_duration(self) -> timedelta:
        durations = [t.hold_duration for t in self.trades.values()
                     if t.hold_duration is not None]
        return max(durations) if durations else timedelta()

    @property
    def trades_per_day(self) -> float:
        days = max((self.end_time - self.start_time).total_seconds() / 86400, 1)
        return self.n_trades / days

    @property
    def avg_monthly_return(self) -> float:
        days = max((self.end_time - self.start_time).total_seconds() / 86400, 1)
        months = days / 30.4375
        if months <= 0 or self.initial_capital == 0:
            return 0.0
        ratio = self.final_capital / self.initial_capital
        # `final_capital` puede ser negativo (es cash crudo, no equity a
        # mercado -- ver docs/plans/bugs.md, Fase 7) -- una potencia
        # fraccionaria de una base negativa da un `complex` en Python, que
        # revienta al guardarse en un FloatField. Sentinel -100.0 (peor
        # retorno posible, capital destruido) en vez de intentar la potencia.
        if ratio <= 0:
            return -100.0
        return (ratio ** (1 / months) - 1) * 100

    @property
    def apr(self) -> float:
        days = max((self.end_time - self.start_time).total_seconds() / 86400, 1)
        years = days / 365.25
        if years <= 0 or self.initial_capital == 0:
            return 0.0
        ratio = self.final_capital / self.initial_capital
        if ratio <= 0:
            return -100.0
        return (ratio ** (1 / years) - 1) * 100

    # --- Drawdown/run-up por tramos ------------------------------------------

    def _legs(self) -> tuple[list[tuple[float, timedelta]], list[tuple[float, timedelta]]]:
        """Segmenta `equity_curve` en tramos de drawdown y de run-up --
        "pico a nuevo máximo histórico", el MISMO criterio que `max_drawdown`
        (confirmado contra la documentación oficial de TradingView): un
        tramo de drawdown empieza en cada pico que sea nuevo máximo
        histórico y termina cuando el equity vuelve a SUPERAR ese pico --
        ahí mismo empieza (y termina) el run-up que lo recuperó. Un wiggle
        local que no llega a superar el pico anterior NO es un tramo nuevo,
        sigue siendo parte del mismo drawdown en curso.

        Devuelve `([(magnitud, duración), ...] de drawdown, ... de run-up)`.
        """
        curve = self.equity_curve
        if len(curve) < 2:
            return [], []
        drawdown_legs: list[tuple[float, timedelta]] = []
        run_up_legs: list[tuple[float, timedelta]] = []
        peak_time, peak_value = curve[0]
        trough_time, trough_value = curve[0]
        in_drawdown = False
        for t, v in curve[1:]:
            if v >= peak_value:
                if in_drawdown:
                    drawdown_legs.append((peak_value - trough_value, trough_time - peak_time))
                    run_up_legs.append((v - trough_value, t - trough_time))
                    in_drawdown = False
                peak_time, peak_value = t, v
                trough_time, trough_value = t, v
            else:
                if v < trough_value:
                    trough_time, trough_value = t, v
                in_drawdown = True
        return drawdown_legs, run_up_legs

    @property
    def avg_drawdown(self) -> float:
        legs, _ = self._legs()
        return sum(m for m, _ in legs) / len(legs) if legs else 0.0

    @property
    def avg_drawdown_duration(self) -> timedelta:
        legs, _ = self._legs()
        if not legs:
            return timedelta()
        return sum((d for _, d in legs), timedelta()) / len(legs)

    @property
    def max_run_up(self) -> float:
        _, legs = self._legs()
        return max((m for m, _ in legs), default=0.0)

    @property
    def avg_run_up(self) -> float:
        _, legs = self._legs()
        return sum(m for m, _ in legs) / len(legs) if legs else 0.0

    @property
    def avg_run_up_duration(self) -> timedelta:
        _, legs = self._legs()
        if not legs:
            return timedelta()
        return sum((d for _, d in legs), timedelta()) / len(legs)

    # --- Sharpe / Sortino -----------------------------------------------------

    def _monthly_returns(self) -> list[float]:
        """Retorno % mes a mes a partir de `equity_curve` -- el ÚLTIMO valor
        de cada mes calendario (la curva ya viene en orden cronológico, así
        que sobrescribir el bucket se queda con el más reciente). Misma
        convención que TradingView (`strategy()`), que calcula Sharpe/Sortino
        sobre retornos MENSUALES, no diarios ni por operación."""
        if len(self.equity_curve) < 2:
            return []
        buckets: dict[tuple[int, int], float] = {}
        for t, v in self.equity_curve:
            buckets[(t.year, t.month)] = v
        values = list(buckets.values())
        if len(values) < 2:
            return []
        returns = []
        for prev, curr in zip(values, values[1:]):
            if prev:
                returns.append((curr - prev) / prev * 100)
        return returns

    @staticmethod
    def _stdev(values: list[float]) -> float:
        if len(values) < 2:
            return 0.0
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
        return variance ** 0.5

    @property
    def sharpe_ratio(self) -> float:
        returns = self._monthly_returns()
        if len(returns) < 2:
            return 0.0
        mean = sum(returns) / len(returns)
        monthly_rf = self.risk_free_rate / 12 * 100
        std = self._stdev(returns)
        if std == 0:
            return 0.0
        return (mean - monthly_rf) / std * (12 ** 0.5)

    @property
    def sortino_ratio(self) -> float:
        returns = self._monthly_returns()
        if len(returns) < 2:
            return 0.0
        mean = sum(returns) / len(returns)
        monthly_rf = self.risk_free_rate / 12 * 100
        downside = [r for r in returns if r < 0]
        if not downside:
            return 0.0
        downside_std = (sum(r ** 2 for r in downside) / len(returns)) ** 0.5
        if downside_std == 0:
            return 0.0
        return (mean - monthly_rf) / downside_std * (12 ** 0.5)

    # --- Velas por operación ----------------------------------------------------

    def _candle_duration(self) -> timedelta | None:
        if not self.timeframe:
            return None
        return _TIMEFRAME_DURATIONS.get(self.timeframe)

    def _avg_bars(self, records: list[TradeRecord]) -> float:
        duration = self._candle_duration()
        if duration is None or not duration.total_seconds():
            return 0.0
        holds = [r.hold_duration for r in records if r.hold_duration is not None]
        if not holds:
            return 0.0
        avg_seconds = sum(h.total_seconds() for h in holds) / len(holds)
        return avg_seconds / duration.total_seconds()

    @property
    def avg_bars_in_trades(self) -> float:
        return self._avg_bars([t for t in self.trades.values() if t.exit_time is not None])

    @property
    def avg_bars_in_winners(self) -> float:
        return self._avg_bars(
            [t for t in self.trades.values() if t.exit_time is not None and (t.pnl or 0) > 0]
        )

    @property
    def avg_bars_in_losers(self) -> float:
        return self._avg_bars(
            [t for t in self.trades.values() if t.exit_time is not None and (t.pnl or 0) <= 0]
        )

    # --- Salida -------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "symbol":                self.symbol,
            "initial_capital":       round(self.initial_capital, 2),
            "final_capital":         round(self.final_capital, 2),
            "total_pnl":             round(self.total_pnl, 2),
            "total_pnl_pct":         round(self.total_pnl_pct, 2),
            "trade_pnl":             round(self._trade_pnl_sum, 2),
            "total_fees":            round(self.total_fees_abs, 2),
            "n_trades":              self.n_trades,
            "n_tp":                  self.n_tp,
            "n_sl":                  self.n_sl,
            "win_rate":              round(self.win_rate, 1),
            "long_trades":           self.long_trades,
            "short_trades":          self.short_trades,
            "long_win_rate":         round(self.long_win_rate, 1),
            "short_win_rate":        round(self.short_win_rate, 1),
            "avg_win":               round(self.avg_win, 2),
            "avg_loss":              round(self.avg_loss, 2),
            "largest_win":           round(self.largest_win, 2),
            "largest_loss":          round(self.largest_loss, 2),
            "profit_factor":         round(self.profit_factor, 2) if self.profit_factor != float("inf") else None,
            "gross_profit":          round(self.gross_profit, 2),
            "gross_loss":            round(self.gross_loss, 2),
            "expectancy":            round(self.expectancy, 2),
            "avg_trade":             round(self.avg_trade, 2),
            "max_consecutive_wins":  self.max_consecutive_wins,
            "max_consecutive_losses": self.max_consecutive_losses,
            "best_run":              round(self.best_run, 2),
            "worst_run":             round(self.worst_run, 2),
            "longest_trade_duration": str(self.longest_trade_duration),
            "trades_per_day":        round(self.trades_per_day, 2),
            "avg_monthly_return":    round(self.avg_monthly_return, 2),
            "apr":                   round(self.apr, 2),
            "max_drawdown":          round(self.max_drawdown, 2),
            "max_drawdown_pct":      round(self.max_drawdown_pct, 2),
            "avg_drawdown":          round(self.avg_drawdown, 2),
            "avg_drawdown_duration": str(self.avg_drawdown_duration),
            "max_run_up":            round(self.max_run_up, 2),
            "avg_run_up":            round(self.avg_run_up, 2),
            "avg_run_up_duration":   str(self.avg_run_up_duration),
            "sharpe_ratio":          round(self.sharpe_ratio, 2),
            "sortino_ratio":         round(self.sortino_ratio, 2),
            "avg_bars_in_trades":    round(self.avg_bars_in_trades, 2),
            "avg_bars_in_winners":   round(self.avg_bars_in_winners, 2),
            "avg_bars_in_losers":    round(self.avg_bars_in_losers, 2),
            "backtest_duration":        str(self.backtest_duration),
            "total_exposure":           str(self.total_exposure),
            "avg_hold_time":            str(self.avg_hold_time),
            "processing_time_seconds":  round(self.processing_time_seconds, 2),
        }

    def summary(self) -> str:
        s = self
        long_line = "=" * 52
        line = "-" * 52
        lines = [
            long_line,
            "  BACKTEST STATS",
            long_line,
            f"  Symbol:            {s.symbol}",
            f"  Period:            {s.start_time}  ->  {s.end_time or 'running'}",
            f"  Duration:          {s.backtest_duration}",
            "",
            f"  Initial Capital:   ${s.initial_capital:>10,.2f}",
            f"  Final Capital:     ${s.final_capital:>10,.2f}",
            f"  Total PnL:         ${s.total_pnl:>+10,.2f}  ({s.total_pnl_pct:+.2f}%)",
            f"  Trade PnL (gross): ${s._trade_pnl_sum:>+10,.2f}",
            f"  Est. Fees:         ${s.total_fees_abs:>10,.2f}",
            f"  Max Drawdown:      ${s.max_drawdown:>10,.2f}  ({s.max_drawdown_pct:.2f}%)",
            "",
            line,
            "  TRADES",
            line,
            f"  Total:             {s.n_trades}",
            f"  TP (Wins):         {s.n_tp}",
            f"  SL (Losses):       {s.n_sl}",
            f"  Win Rate:          {s.win_rate:.1f}%",
            f"  Long Trades:       {s.long_trades}  (Win Rate: {s.long_win_rate:.0f}%)",
            f"  Short Trades:      {s.short_trades}  (Win Rate: {s.short_win_rate:.0f}%)",
            f"  Avg Win:           ${s.avg_win:>+10,.2f}",
            f"  Avg Loss:          ${s.avg_loss:>+10,.2f}",
            f"  Avg Trade:         ${s.avg_trade:>+10,.2f}",
            f"  Largest Win:       ${s.largest_win:>+10,.2f}",
            f"  Largest Loss:      ${s.largest_loss:>+10,.2f}",
            f"  Profit Factor:     {s.profit_factor:.2f}",
            f"  Expectancy:        ${s.expectancy:>+10,.2f}",
            "",
            line,
            "  STREAKS",
            line,
            f"  Max Consec. Wins:  {s.max_consecutive_wins}",
            f"  Max Consec. Losses:{s.max_consecutive_losses}",
            f"  Best Run:          ${s.best_run:>+10,.2f}",
            f"  Worst Run:         ${s.worst_run:>+10,.2f}",
            "",
            line,
            "  TIME",
            line,
            f"  Exposure Time:     {s.total_exposure}",
            f"  Avg Hold Time:     {s.avg_hold_time}",
            f"  Longest Trade:     {s.longest_trade_duration}",
            f"  Trades per Day:    {s.trades_per_day:.2f}",
            f"  Processing Time:    {s.processing_time_seconds:.1f}s",
            f"  Avg Monthly Ret:   {s.avg_monthly_return:+.2f}%",
            f"  APR:               {s.apr:+.2f}%",
            long_line,
        ]
        return "\n".join(lines)
