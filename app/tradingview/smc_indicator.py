import numpy as np
import pandas as pd
import math
from typing import List, Optional
from app.tradingview.constants import (
    ATR,
    BEARISH,
    BEARISH_LEG,
    BULLISH,
    BULLISH_LEG,
    CLOSE,
)
from app.tradingview.types import (
    Direction,
    EqualLevel,
    FairValueGap,
    OrderBlock,
    Pivot,
    SMCConfig,
    SMCResult,
    StructureEvent,
    StructureType,
    SwingType,
    TrailingExtremes,
    TrendZone,
)


"""
smc_indicator.py

Python translation of the LuxAlgo Smart Money Concepts Pine Script indicator.

Execution model: bar-by-bar loop that mirrors Pine Script's implicit per-bar
execution, preserving all 'var' persistent state across bars.

Visualization functions (draw*, fairValueGapBox) are intentionally omitted.
Only the calculation / detection logic is implemented.
"""


class SMCIndicator:
    """
    Stateful bar-by-bar SMC indicator.

    Usage:
        config = SMCConfig(swing_length=50)
        result = SMCIndicator(config).run(df)

    df must have columns: open, high, low, close
    df.index can be DatetimeIndex or RangeIndex.
    """

    def __init__(self, config: Optional[SMCConfig] = None) -> None:
        self.config = config or SMCConfig()
        self._reset()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(
        self,
        df: pd.DataFrame,
        precomputed_atr: Optional[np.ndarray] = None,
    ) -> SMCResult:
        """
        Process every bar and return a SMCResult.

        precomputed_atr: ATR array ya calentado (misma longitud que df).
            Útil cuando df empieza con menos de 200 barras de historia
            y se quiere evitar los NaN del warmup.  Calcular con:
                extended_df = fetch(start - 6meses, end)
                atr_full = SMCIndicator._compute_atr(h, l, c, 200)
                precomputed_atr = atr_full[-len(df):]
        """
        self._reset()

        self.df = df.copy()
        df = df.copy()
        df.columns = [c.lower() for c in df.columns]

        # Store real timestamps for rendering (Pine: times array)
        if "date" in df.columns:
            self._dates = df["date"].tolist()
        else:
            self._dates = []

        opens  = df["open"].to_numpy(dtype=float)
        highs  = df["high"].to_numpy(dtype=float)
        lows   = df["low"].to_numpy(dtype=float)
        closes = df["close"].to_numpy(dtype=float)

        if precomputed_atr is not None:
            atr_series = precomputed_atr
        else:
            atr_series = self._compute_atr(highs, lows, closes, period=200)

        n = len(df)

        # Per-bar signal arrays
        sig_swing_bos       = np.zeros(n, dtype="int8")
        sig_swing_choch     = np.zeros(n, dtype="int8")
        sig_internal_bos    = np.zeros(n, dtype="int8")
        sig_internal_choch  = np.zeros(n, dtype="int8")
        sig_swing_ph        = np.full(n, np.nan)
        sig_swing_pl        = np.full(n, np.nan)
        sig_internal_ph     = np.full(n, np.nan)
        sig_internal_pl     = np.full(n, np.nan)
        sig_equal_high      = np.zeros(n, dtype=bool)
        sig_equal_low       = np.zeros(n, dtype=bool)

        for i in range(n):
            o, h, l, c = opens[i], highs[i], lows[i], closes[i]
            bar_atr = atr_series[i]
            bar_timestamp_ms  = int(df.index[i].timestamp() * 1000) if hasattr(df.index[i], "timestamp") else i

            # ----------------------------------------------------------------
            # Pine lines 315-330 (executed at every bar)
            # ----------------------------------------------------------------
            # volatilityMeasure / highVolatilityBar / parsedHigh / parsedLow
            if self.config.ob_filter == ATR:
                vol = bar_atr
            else:
                # ta.cum(ta.tr) / bar_index  — cumulative mean true range
                tr = self._true_range(highs, lows, closes, i)
                self._cum_tr += tr
                vol = self._cum_tr / (i + 1) if i > 0 else tr

            high_vol_bar = (h - l) >= 2 * vol
            parsed_high = l if high_vol_bar else h
            parsed_low  = h if high_vol_bar else l

            self._parsed_highs.append(parsed_high)
            self._parsed_lows.append(parsed_low)
            self._highs.append(h)
            self._lows.append(l)
            self._timestamps.append(bar_timestamp_ms)

            # ----------------------------------------------------------------
            # updateTrailingExtremes()
            # Pine lines 709-713
            # ----------------------------------------------------------------
            self._update_trailing_extremes(h, l, bar_timestamp_ms, i)

            # ----------------------------------------------------------------
            # getCurrentStructure calls
            # Pine lines 782-786
            # ----------------------------------------------------------------
            swing_ph, swing_pl = self._get_current_structure(
                i, self.config.swing_length, highs, lows, bar_atr,
                equal_high_low=False, internal=False
            )
            int_ph, int_pl = self._get_current_structure(
                i, self.config.internal_length, highs, lows, bar_atr,
                equal_high_low=False, internal=True
            )
            if self.config.detect_equal_hl:
                eq_h, eq_l = self._get_current_structure(
                    i, self.config.equal_length, highs, lows, bar_atr,
                    equal_high_low=True, internal=False
                )
                sig_equal_high[i] = not math.isnan(eq_h)
                sig_equal_low[i]  = not math.isnan(eq_l)
            else:
                eq_h = eq_l = math.nan

            if not math.isnan(swing_ph):
                sig_swing_ph[i] = swing_ph
            if not math.isnan(swing_pl):
                sig_swing_pl[i] = swing_pl
            if not math.isnan(int_ph):
                sig_internal_ph[i] = int_ph
            if not math.isnan(int_pl):
                sig_internal_pl[i] = int_pl

            # ----------------------------------------------------------------
            # displayStructure calls
            # Pine lines 788-798
            # ----------------------------------------------------------------
            prev_close = closes[i - 1] if i > 0 else math.nan

            prev_int_trend = self._internal_trend
            int_bos, int_choch = self._detect_structure(
                i, h, l, c, prev_close, o, internal=True
            )

            # Track internal trend zones (Pine: candleColor = internalTrend.bias)
            if self._internal_trend != prev_int_trend:
                if prev_int_trend != 0:
                    self._trend_zones.append(TrendZone(
                        start_index=self._trend_zone_start,
                        end_index=i - 1,
                        direction=Direction.BULLISH if prev_int_trend == BULLISH else Direction.BEARISH,
                        start_time=self._date_at(self._trend_zone_start),
                        end_time=self._date_at(i - 1),
                    ))
                self._trend_zone_start = i
                self._trend_zone_dir   = self._internal_trend

            sw_bos, sw_choch = self._detect_structure(
                i, h, l, c, prev_close, o, internal=False
            )

            sig_internal_bos[i]   = int_bos
            sig_internal_choch[i] = int_choch
            sig_swing_bos[i]      = sw_bos
            sig_swing_choch[i]    = sw_choch

            # ----------------------------------------------------------------
            # deleteOrderBlocks
            # Pine lines 794-798
            # ----------------------------------------------------------------
            self._delete_order_blocks(i, h, l, c, internal=True)
            self._delete_order_blocks(i, h, l, c, internal=False)

            # ----------------------------------------------------------------
            # Fair Value Gaps
            # Pine lines 779-780, 800-801
            # ----------------------------------------------------------------
            if self.config.detect_fvg and i >= 2:
                self._detect_fair_value_gaps(i, highs, lows, closes, opens)
                self._delete_fair_value_gaps(i, h, l)

        # Close the last open trend zone
        if self._trend_zone_dir != 0:
            self._trend_zones.append(TrendZone(
                start_index=self._trend_zone_start,
                end_index=n - 1,
                direction=Direction.BULLISH if self._trend_zone_dir == BULLISH else Direction.BEARISH,
                start_time=self._date_at(self._trend_zone_start),
                end_time=self._date_at(n - 1),
            ))

        # Build signals DataFrame
        date_index = df.index
        signals = pd.DataFrame(
            {
                "swing_bos":        sig_swing_bos,
                "swing_choch":      sig_swing_choch,
                "internal_bos":     sig_internal_bos,
                "internal_choch":   sig_internal_choch,
                "swing_pivot_high": sig_swing_ph,
                "swing_pivot_low":  sig_swing_pl,
                "internal_pivot_high": sig_internal_ph,
                "internal_pivot_low":  sig_internal_pl,
                "equal_high":       sig_equal_high,
                "equal_low":        sig_equal_low,
            },
            index=date_index,
        )

        return SMCResult(
            structure_events=list(self._structure_events),
            swing_order_blocks=list(self._swing_obs),
            internal_order_blocks=list(self._internal_obs),
            fair_value_gaps=list(self._fair_value_gaps),
            equal_highs=list(self._equal_highs),
            equal_lows=list(self._equal_lows),
            trailing=self._trailing,
            trends=list(self._trend_zones),
            signals=signals,
        )

    # ------------------------------------------------------------------
    # State reset
    # ------------------------------------------------------------------

    def _reset(self) -> None:
        # Pine: var pivot swingHigh / swingLow / internalHigh / internalLow
        self._swing_high    = Pivot()
        self._swing_low     = Pivot()
        self._internal_high = Pivot()
        self._internal_low  = Pivot()
        self._equal_high_pv = Pivot()
        self._equal_low_pv  = Pivot()

        # Pine: var trend swingTrend / internalTrend
        self._swing_trend    = 0   # 0 = unset, BULLISH=1, BEARISH=-1
        self._internal_trend = 0

        # Pine: var trailingExtremes trailing
        self._trailing = TrailingExtremes()

        # Pine: var array<orderBlock> swingOrderBlocks / internalOrderBlocks
        self._swing_obs:    List[OrderBlock]    = []
        self._internal_obs: List[OrderBlock]    = []

        # Pine: var array<fairValueGap> fairValueGaps
        self._fair_value_gaps: List[FairValueGap] = []

        # Pine: var array<float> parsedHighs / parsedLows / highs / lows / times
        self._parsed_highs: List[float] = []
        self._parsed_lows:  List[float] = []
        self._highs:        List[float] = []
        self._lows:         List[float] = []
        self._timestamps:   List[int]   = []

        # Real pd.Timestamp per bar (from df["date"] when available)
        self._dates: list = []

        # Persistent leg state per size (Pine: var leg = 0 inside leg())
        self._leg_state: dict[int, int] = {}

        # Cumulative true range accumulator (for RANGE ob_filter)
        self._cum_tr: float = 0.0

        # Output accumulators
        self._structure_events: List[StructureEvent] = []
        self._equal_highs: List[EqualLevel] = []
        self._equal_lows:  List[EqualLevel] = []

        # Trend zone tracking (equiv. to Pine "Color Candles" / internalTrend.bias)
        self._trend_zones:      List[TrendZone] = []
        self._trend_zone_start: int = 0   # bar index where current zone started
        self._trend_zone_dir:   int = 0   # 0=unset, BULLISH=1, BEARISH=-1

    
    def _date_at(self, idx: int):
        """Returns the pd.Timestamp at bar idx, or None if unavailable."""
        if self._dates and 0 <= idx < len(self._dates):
            return self._dates[idx]
        return None

    # ------------------------------------------------------------------
    # _compute_leg — Pine: leg(int size)
    # ------------------------------------------------------------------

    def _compute_leg(self, i: int, size: int, highs: np.ndarray, lows: np.ndarray) -> int:
        """
        Returns the current leg value at bar i for the given size.

        Pine logic:
            var leg = 0
            newLegHigh = high[size] > ta.highest(size)
            newLegLow  = low[size]  < ta.lowest(size)
            if newLegHigh  → leg := BEARISH_LEG
            else if newLegLow → leg := BULLISH_LEG

        'high[size]' at bar i is highs[i - size].
        'ta.highest(size)' at bar i is max(highs[i-size+1 : i+1]).
        """
        current = self._leg_state.get(size, BEARISH_LEG)

        if i < size:
            self._leg_state[size] = current
            return current

        pivot_bar_high = highs[i - size]
        pivot_bar_low  = lows[i - size]
        window_high    = highs[i - size + 1: i + 1].max()
        window_low     = lows[i - size + 1: i + 1].min()

        if pivot_bar_high > window_high:
            current = BEARISH_LEG
        elif pivot_bar_low < window_low:
            current = BULLISH_LEG
        # else: no change — var state persists

        self._leg_state[size] = current
        return current

    # ------------------------------------------------------------------
    # _get_current_structure — Pine: getCurrentStructure(size, equalHighLow, internal)
    # ------------------------------------------------------------------

    def _get_current_structure(
        self,
        i: int,
        size: int,
        highs: np.ndarray,
        lows: np.ndarray,
        atr: float,
        equal_high_low: bool = False,
        internal: bool = False,
    ):
        """
        Detects new pivot highs / lows and updates the corresponding Pivot
        objects.  Also detects equal highs/lows when equal_high_low=True.

        Returns (pivot_high_price, pivot_low_price) — NaN if none detected
        on this bar.
        """
        prev_leg = self._leg_state.get(size, BEARISH_LEG)
        current_leg = self._compute_leg(i, size, highs, lows)

        new_pivot   = current_leg != prev_leg
        pivot_low   = new_pivot and (current_leg - prev_leg) == 1   # BEARISH→BULLISH (+1)
        pivot_high  = new_pivot and (current_leg - prev_leg) == -1  # BULLISH→BEARISH (-1)

        detected_ph = math.nan
        detected_pl = math.nan

        if not new_pivot or i < size:
            return detected_ph, detected_pl

        if pivot_low:
            p_ivot = (
                self._equal_low_pv  if equal_high_low else
                self._internal_low  if internal else
                self._swing_low
            )

            pivot_price = lows[i - size]
            pivot_ts    = self._date_at(i - size)
            pivot_idx   = i - size

            # Equal lows detection
            if equal_high_low and not math.isnan(p_ivot.level):
                if abs(p_ivot.level - pivot_price) < self.config.equal_threshold * atr:
                    self._equal_lows.append(
                        EqualLevel(
                            c1=self.df.iloc[p_ivot.bar_index],
                            c2=self.df.iloc[pivot_idx],
                            first_index=p_ivot.bar_index,
                            second_index=pivot_idx,
                            price=pivot_price,
                            bullish=True,
                            first_time=p_ivot.timestamp,
                            second_time=pivot_ts,
                        )
                    )
                    detected_pl = pivot_price

            p_ivot.previous_level = p_ivot.level
            p_ivot.level          = pivot_price
            p_ivot.crossed        = False
            p_ivot.timestamp      = pivot_ts
            p_ivot.bar_index      = pivot_idx

            # Swing label (HH / HL / LH / LL)
            if not equal_high_low and not internal:
                p_ivot.swing_type = (
                    SwingType.HL if (not math.isnan(p_ivot.previous_level) and pivot_price > p_ivot.previous_level)
                    else SwingType.LL
                )

            # Update trailing extremes (Pine lines 431-434)
            if not equal_high_low and not internal:
                self._trailing.lowest            = p_ivot.level
                self._trailing.last_pivot_timestamp = p_ivot.timestamp
                self._trailing.last_pivot_index  = p_ivot.bar_index

            if not equal_high_low:
                detected_pl = pivot_price

        elif pivot_high:
            p_ivot = (
                self._equal_high_pv if equal_high_low else
                self._internal_high if internal else
                self._swing_high
            )

            pivot_price = highs[i - size]
            pivot_ts    = self._date_at(i - size)
            pivot_idx   = i - size

            # Equal highs detection
            if equal_high_low and not math.isnan(p_ivot.level):
                if abs(p_ivot.level - pivot_price) < self.config.equal_threshold * atr:
                    self._equal_highs.append(
                        EqualLevel(
                            c1=self.df.iloc[p_ivot.bar_index],
                            c2=self.df.iloc[pivot_idx],
                            first_index=p_ivot.bar_index,
                            second_index=pivot_idx,
                            price=pivot_price,
                            bullish=False,
                            first_time=p_ivot.timestamp,
                            second_time=pivot_ts,
                        )
                    )
                    detected_ph = pivot_price

            p_ivot.previous_level = p_ivot.level
            p_ivot.level          = pivot_price
            p_ivot.crossed        = False
            p_ivot.timestamp      = pivot_ts
            p_ivot.bar_index      = pivot_idx

            if not equal_high_low and not internal:
                p_ivot.swing_type = (
                    SwingType.HH if (not math.isnan(p_ivot.previous_level) and pivot_price > p_ivot.previous_level)
                    else SwingType.LH
                )

            if not equal_high_low and not internal:
                self._trailing.highest             = p_ivot.level
                self._trailing.last_pivot_timestamp = p_ivot.timestamp
                self._trailing.last_pivot_index    = p_ivot.bar_index

            if not equal_high_low:
                detected_ph = pivot_price

        return detected_ph, detected_pl

    # ------------------------------------------------------------------
    # _detect_structure — Pine: displayStructure(internal)
    # (detection logic only, no drawing)
    # ------------------------------------------------------------------

    def _detect_structure(
        self,
        i: int,
        h: float, l: float, c: float,
        prev_close: float,
        o: float,
        internal: bool = False,
    ):
        """
        Detects BOS / CHoCH by checking crossovers of pivot levels.

        Returns (bos_signal, choch_signal) where each is:
            +1 = bullish event
            -1 = bearish event
             0 = no event
        """
        bos_signal   = 0
        choch_signal = 0

        # Confluence filter (Pine lines 555-557)
        bullish_bar = True
        bearish_bar = True
        if self.config.confluence_filter:
            body_top    = max(c, o)
            body_bottom = min(c, o)
            bullish_bar = (h - body_top)  > (body_bottom - l)
            bearish_bar = (h - body_top)  < (body_bottom - l)

        # ---- Bullish crossover (close crosses above pivot high) ----
        ph_pivot = self._internal_high if internal else self._swing_high

        extra_bull = (
            self._internal_high.level != self._swing_high.level and bullish_bar
            if internal else True
        )

        if not math.isnan(ph_pivot.level) and not ph_pivot.crossed and extra_bull:
            crossover = (
                not math.isnan(prev_close)
                and prev_close < ph_pivot.level
                and c >= ph_pivot.level
            )
            if crossover:
                # Read trend at this moment (Pine: t_rend is a reference to the UDT)
                trend = self._internal_trend if internal else self._swing_trend
                tag = StructureType.CHOCH if trend == BEARISH else StructureType.BOS

                ph_pivot.crossed = True
                if internal:
                    self._internal_trend = BULLISH
                else:
                    self._swing_trend = BULLISH

                event = StructureEvent(
                    c1=self.df.iloc[ph_pivot.bar_index],
                    c2=self.df.iloc[i],
                    structure=tag,
                    direction=Direction.BULLISH,
                    pivot=Pivot(
                        level=ph_pivot.level,
                        previous_level=ph_pivot.previous_level,
                        crossed=True,
                        bar_index=ph_pivot.bar_index,
                        timestamp=ph_pivot.timestamp,
                    ),
                    broken_index=i,
                    broken_price=c,
                    internal=internal,
                    broken_time=self._date_at(i),
                )
                self._structure_events.append(event)

                if tag == StructureType.CHOCH:
                    choch_signal = 1
                else:
                    bos_signal = 1

                # Store order block (Pine lines 586-587)
                self._store_order_block(i, ph_pivot, internal=internal, bias=BULLISH)

        # ---- Bearish crossunder (close crosses below pivot low) ----
        pl_pivot = self._internal_low if internal else self._swing_low

        extra_bear = (
            self._internal_low.level != self._swing_low.level and bearish_bar
            if internal else True
        )

        if not math.isnan(pl_pivot.level) and not pl_pivot.crossed and extra_bear:
            crossunder = (
                not math.isnan(prev_close)
                and prev_close > pl_pivot.level
                and c <= pl_pivot.level
            )
            if crossunder:
                # Re-read trend — may have been updated by the bullish block above
                trend = self._internal_trend if internal else self._swing_trend
                tag = StructureType.CHOCH if trend == BULLISH else StructureType.BOS

                pl_pivot.crossed = True
                if internal:
                    self._internal_trend = BEARISH
                else:
                    self._swing_trend = BEARISH

                event = StructureEvent(
                    structure=tag,
                    direction=Direction.BEARISH,
                    pivot=Pivot(
                        level=pl_pivot.level,
                        previous_level=pl_pivot.previous_level,
                        crossed=True,
                        bar_index=pl_pivot.bar_index,
                        timestamp=pl_pivot.timestamp,
                    ),
                    broken_index=i,
                    broken_price=c,
                    internal=internal,
                    broken_time=self._date_at(i),
                )
                self._structure_events.append(event)

                if tag == StructureType.CHOCH:
                    choch_signal = -1
                else:
                    bos_signal = -1

                # Store order block (Pine lines 611-612)
                self._store_order_block(i, pl_pivot, internal=internal, bias=BEARISH)

        return bos_signal, choch_signal

    # ------------------------------------------------------------------
    # _store_order_block — Pine: storeOrdeBlock(pivot, internal, bias)
    # ------------------------------------------------------------------

    def _store_order_block(
        self,
        i: int,
        p_ivot: Pivot,
        internal: bool,
        bias: int,
    ) -> None:
        """
        Finds the most extreme parsed bar between the pivot and current bar,
        then creates an OrderBlock from it.

        Pine:
            if bias == BEARISH
                a_rray      := parsedHighs.slice(p_ivot.barIndex, bar_index)
                parsedIndex := p_ivot.barIndex + a_rray.indexof(a_rray.max())
            else
                a_rray      := parsedLows.slice(p_ivot.barIndex, bar_index)
                parsedIndex := p_ivot.barIndex + a_rray.indexof(a_rray.min())
        """
        pivot_idx = p_ivot.bar_index
        if pivot_idx < 0 or pivot_idx >= i:
            return

        obs = self._internal_obs if internal else self._swing_obs

        if bias == BEARISH:
            segment = self._parsed_highs[pivot_idx:i]
            if not segment:
                return
            local_idx = int(np.argmax(segment))
        else:
            segment = self._parsed_lows[pivot_idx:i]
            if not segment:
                return
            local_idx = int(np.argmin(segment))

        parsed_idx = pivot_idx + local_idx

        order_block = OrderBlock(
            top=self._parsed_highs[parsed_idx],
            bottom=self._parsed_lows[parsed_idx],
            timestamp=self._date_at(parsed_idx),
            bar_index=parsed_idx,
            direction=bias,
        )

        if len(obs) >= 100:
            obs.pop()
        obs.insert(0, order_block)

    # ------------------------------------------------------------------
    # _delete_order_blocks — Pine: deleteOrderBlocks(internal)
    # ------------------------------------------------------------------

    def _delete_order_blocks(
        self,
        i: int,
        h: float, l: float, c: float,
        internal: bool,
    ) -> None:
        """
        Removes order blocks that have been mitigated by price.

        Pine:
            if mitigation == CLOSE → use close / close
            else                   → use high / low
        """
        obs = self._internal_obs if internal else self._swing_obs

        bear_src = c if self.config.ob_mitigation == CLOSE else h
        bull_src = c if self.config.ob_mitigation == CLOSE else l

        to_remove = []
        for idx, ob in enumerate(obs):
            if ob.direction == BEARISH and bear_src > ob.top:
                ob.mitigated = True
                to_remove.append(idx)
            elif ob.direction == BULLISH and bull_src < ob.bottom:
                ob.mitigated = True
                to_remove.append(idx)

        for idx in reversed(to_remove):
            obs.pop(idx)

    # ------------------------------------------------------------------
    # _detect_fair_value_gaps — Pine: drawFairValueGaps() logic only
    # ------------------------------------------------------------------

    def _detect_fair_value_gaps(
        self,
        i: int,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        opens: np.ndarray,
    ) -> None:
        """
        Detects bullish and bearish fair value gaps.

        Pine (simplified, same-timeframe path):
            lastClose  = close[1]
            lastOpen   = open[1]
            currentHigh = high[0]
            currentLow  = low[0]
            last2High  = high[2]
            last2Low   = low[2]

            barDeltaPercent = (lastClose - lastOpen) / (lastOpen * 100)
            bullishFVG = currentLow > last2High and lastClose > last2High
            bearishFVG = currentHigh < last2Low and lastClose < last2Low
        """
        last_close  = closes[i - 1]
        last_open   = opens[i - 1]
        curr_high   = highs[i]
        curr_low    = lows[i]
        last2_high  = highs[i - 2]
        last2_low   = lows[i - 2]

        bar_delta = (last_close - last_open) / (last_open * 100) if last_open != 0 else 0.0

        # Threshold (cumulative mean of |barDelta| * 2, simplified here)
        threshold = 0.0  # when fairValueGapsThresholdInput=False (default off)

        bullish_fvg = curr_low > last2_high and last_close > last2_high and bar_delta > threshold
        bearish_fvg = curr_high < last2_low and last_close < last2_low and -bar_delta > threshold

        if bullish_fvg:
            self._fair_value_gaps.insert(
                0,
                FairValueGap(
                    top=curr_low,
                    bottom=last2_high,
                    direction=BULLISH,
                    left_index=i - 1,
                    right_index=i,
                    left_time=self._date_at(i - 1),
                ),
            )

        if bearish_fvg:
            self._fair_value_gaps.insert(
                0,
                FairValueGap(
                    top=last2_low,
                    bottom=curr_high,
                    direction=BEARISH,
                    left_index=i - 1,
                    right_index=i,
                    left_time=self._date_at(i - 1),
                ),
            )

    # ------------------------------------------------------------------
    # _delete_fair_value_gaps — Pine: deleteFairValueGaps()
    # ------------------------------------------------------------------

    def _delete_fair_value_gaps(self, i: int, h: float, l: float) -> None:
        """
        Removes filled FVGs.

        Pine:
            if (low < eachFVG.bottom and bias == BULLISH) or
               (high > eachFVG.top   and bias == BEARISH)
        """
        to_remove = []
        for idx, fvg in enumerate(self._fair_value_gaps):
            if fvg.direction == BULLISH and l < fvg.bottom:
                fvg.filled = True
                to_remove.append(idx)
            elif fvg.direction == BEARISH and h > fvg.top:
                fvg.filled = True
                to_remove.append(idx)

        for idx in reversed(to_remove):
            self._fair_value_gaps.pop(idx)

    # ------------------------------------------------------------------
    # _update_trailing_extremes — Pine: updateTrailingExtremes()
    # ------------------------------------------------------------------

    def _update_trailing_extremes(
        self, h: float, l: float, ts: int, bar_idx: int
    ) -> None:
        """
        Pine lines 709-713:
            trailing.top         := math.max(high, trailing.top)
            trailing.lastTopTime := trailing.top == high ? time : trailing.lastTopTime
            trailing.bottom      := math.min(low, trailing.bottom)
            trailing.lastBottomTime := trailing.bottom == low ? time : trailing.lastBottomTime

        math.max(x, na) == x in Pine, so na (inf here) is ignored.
        """
        t = self._trailing

        new_top = h if math.isinf(t.highest) else max(h, t.highest)
        t.highest = new_top
        if new_top == h:
            t.highest_timestamp = ts
            t.highest_index     = bar_idx

        new_bottom = l if math.isinf(t.lowest) else min(l, t.lowest)
        t.lowest = new_bottom
        if new_bottom == l:
            t.lowest_timestamp = ts
            t.lowest_index     = bar_idx

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_atr(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        period: int = 200,
    ) -> np.ndarray:
        """
        Wilder ATR — equivalent to ta.atr(period) in Pine.
        Returns NaN for the first `period` bars.
        """
        n = len(highs)
        tr = np.empty(n)
        tr[0] = highs[0] - lows[0]
        for k in range(1, n):
            tr[k] = max(
                highs[k] - lows[k],
                abs(highs[k] - closes[k - 1]),
                abs(lows[k]  - closes[k - 1]),
            )

        atr = np.full(n, np.nan)
        if n < period:
            return atr

        # Seed with simple mean
        atr[period - 1] = tr[:period].mean()
        alpha = 1.0 / period
        for k in range(period, n):
            atr[k] = atr[k - 1] * (1 - alpha) + tr[k] * alpha

        return atr
    
    @staticmethod
    def _true_range(
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        i: int,
    ) -> float:
        if i == 0:
            return highs[0] - lows[0]
        return max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i]  - closes[i - 1]),
        )


# ---------------------------------------------------------------------------
# Detección de EQH/EQL por tolerancia porcentual (alternativa al enfoque Pine)
#
# A diferencia de SMCIndicator (umbral ATR, restringido a swing pivots) esta
# función implementa la definición de docs/"estrategia resumen
# complementario.md":
#   - compara TODAS las velas entre sí, no solo swing pivots — un máximo/
#     mínimo igual puede formarse en cualquier vela
#   - sin restricción de distancia entre los dos toques
#   - usa tolerancia relativa:  |p1 - p2| / p1 <= tolerance_pct
#   - verifica que el nivel no haya sido roto entre los dos toques
#   - no requiere warmup de ATR → funciona desde la barra 0
# ---------------------------------------------------------------------------

def find_equals_in_ohvl(
    df: pd.DataFrame,
    result: SMCResult,
    tolerance_pct: float = 0.003,
) -> tuple[list[EqualLevel], list[EqualLevel]]:
    """
    Detecta EQH y EQL comparando los highs/lows de TODAS las velas del
    DataFrame entre sí (no solo los swing pivots de SMCIndicator), usando
    tolerancia porcentual y sin restricción de distancia entre las velas
    comparadas:

        abs(high1 - high2) / high1 <= tolerance_pct  → EQH
        abs(low1  - low2)  / low1  <= tolerance_pct  → EQL

    Args:
        df:            DataFrame OHLCV original pasado a SMCIndicator.run()
        result:        SMCResult al que se le asignan equal_highs/equal_lows
        tolerance_pct: Tolerancia relativa (0.003 = 0.3 %)

    Returns:
        (equal_highs, equal_lows): listas de EqualLevel compatibles con result
    """
    _df = df.copy()
    _df.columns = [c.lower() for c in _df.columns]
    highs = _df["high"].to_numpy(dtype=float)
    lows  = _df["low"].to_numpy(dtype=float)
    dates = _df["date"].tolist() if "date" in _df.columns else [None] * len(highs)

    all_idx = list(range(len(highs)))

    equal_highs = _group_equal_pct(highs, lows, all_idx, list(highs), tolerance_pct, is_high=True)
    equal_lows  = _group_equal_pct(highs, lows, all_idx, list(lows),  tolerance_pct, is_high=False)

    for eqh in equal_highs:
        eqh.c1 = df.iloc[eqh.first_index]
        eqh.c2 = df.iloc[eqh.second_index]
        eqh.first_time  = dates[eqh.first_index]
        eqh.second_time = dates[eqh.second_index]

    for eql in equal_lows:
        eql.c1 = df.iloc[eql.first_index]
        eql.c2 = df.iloc[eql.second_index]
        eql.first_time  = dates[eql.first_index]
        eql.second_time = dates[eql.second_index]

    result.equal_highs = equal_highs
    result.equal_lows = equal_lows

    return equal_highs, equal_lows


def _group_equal_pct(
    highs: np.ndarray,
    lows: np.ndarray,
    bar_indices: list[int],
    prices: list[float],
    tolerance_pct: float,
    is_high: bool,
) -> list[EqualLevel]:
    levels: list[EqualLevel] = []
    used: set[int] = set()

    for i, (bar_a, price_a) in enumerate(zip(bar_indices, prices)):
        if i in used:
            continue

        upper = price_a * (1 + tolerance_pct)
        lower = price_a * (1 - tolerance_pct)
        group = [(bar_a, price_a)]
        used.add(i)

        for j in range(i + 1, len(bar_indices)):
            if j in used:
                continue

            last_bar = group[-1][0]
            bar_j    = bar_indices[j]
            price_j  = prices[j]

            # Romper si el nivel fue penetrado entre el último toque y este swing
            between_h = highs[last_bar + 1: bar_j + 1]
            between_l = lows[last_bar + 1: bar_j + 1]
            if is_high:
                if len(between_h) and (between_h > upper).any():
                    break
                if lower <= price_j <= upper:
                    group.append((bar_j, price_j))
                    used.add(j)
            else:
                if len(between_l) and (between_l < lower).any():
                    break
                if lower <= price_j <= upper:
                    group.append((bar_j, price_j))
                    used.add(j)

        if len(group) < 2:
            continue

        avg_price = sum(p for _, p in group) / len(group)
        for k in range(len(group) - 1):
            levels.append(EqualLevel(
                first_index=group[k][0],
                second_index=group[k + 1][0],
                price=avg_price,
                bullish=not is_high,
            ))

    return levels
