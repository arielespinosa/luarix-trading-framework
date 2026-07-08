import pandas as pd

from pandas_luarix._core.enums import EqualLevelMethod, ObMitigation, VolatilityMethod
from pandas_luarix._core.equal_levels import detect_equal_levels_atr_pivot, detect_equal_levels_pct_range
from pandas_luarix._core.order_blocks import build_order_blocks, mitigate_order_blocks
from pandas_luarix._core.pivots import find_pivots
from pandas_luarix._core.trend import track_structure_events
from pandas_luarix._core.validation import (
    check_positive_float,
    check_positive_int,
    require_min_rows,
    validate_ohlc_columns,
)
from pandas_luarix._core.volatility import parsed_high_low


@pd.api.extensions.register_dataframe_accessor("structure")
class StructureAccessor:
    """Pattern-detection primitives: pivots/swings, equal highs/lows, BOS/CHoCH, order blocks."""

    def __init__(self, df: pd.DataFrame):
        validate_ohlc_columns(df)
        self._df = df

    # ---- Swings ----

    def swings(self, length: int = 50) -> pd.DataFrame:
        """Rows at every confirmed pivot's origin bar (high and low), with a `swing_type` column."""
        check_positive_int("length", length)
        require_min_rows(self._df, length * 2 + 1, context=f"swings(length={length})")
        df = self._df
        pivot_high, pivot_low = find_pivots(df["high"], df["low"], length)

        high_origins = pivot_high.notna().to_numpy().nonzero()[0] - length
        low_origins = pivot_low.notna().to_numpy().nonzero()[0] - length
        high_rows = df.iloc[high_origins].copy()
        high_rows["swing_type"] = "high"
        low_rows = df.iloc[low_origins].copy()
        low_rows["swing_type"] = "low"
        return pd.concat([high_rows, low_rows]).sort_index()

    def _swing_side(self, length: int, is_high: bool, include_mitigated: bool) -> pd.DataFrame:
        check_positive_int("length", length)
        side = "high" if is_high else "low"
        require_min_rows(self._df, length * 2 + 1, context=f"swing_{side}(length={length})")
        df = self._df
        pivot_high, pivot_low = find_pivots(df["high"], df["low"], length)
        pivot = pivot_high if is_high else pivot_low
        confirm_positions = pivot.notna().to_numpy().nonzero()[0]
        close = df["close"].to_numpy()

        rows_idx = []
        mitigated_flags = []
        for confirm_pos in confirm_positions:
            origin_pos = confirm_pos - length
            level = pivot.iloc[confirm_pos]
            seg = close[origin_pos + 1 :]
            mit = (bool((seg > level).any()) if is_high else bool((seg < level).any())) if len(seg) else False
            rows_idx.append(origin_pos)
            mitigated_flags.append(mit)

        if not rows_idx:
            result = df.iloc[0:0].copy()
            result["mitigated"] = pd.Series(dtype=bool)
            return result

        result = df.iloc[rows_idx].copy()
        result["mitigated"] = mitigated_flags
        if not include_mitigated:
            result = result[~result["mitigated"]]
        return result

    def swing_high(self, length: int = 50, include_mitigated: bool = False) -> pd.DataFrame:
        """Rows at confirmed pivot highs; `mitigated`=True once price later closes above the level."""
        return self._swing_side(length, True, include_mitigated)

    def swing_low(self, length: int = 50, include_mitigated: bool = False) -> pd.DataFrame:
        """Rows at confirmed pivot lows; `mitigated`=True once price later closes below the level."""
        return self._swing_side(length, False, include_mitigated)

    # ---- Equal highs / lows ----

    def _equal_side(
        self,
        length: int,
        method: EqualLevelMethod,
        equal_threshold: float,
        atr_period: int,
        tolerance_pct: float,
        include_mitigated: bool,
        is_high: bool,
    ) -> list[pd.DataFrame]:
        method = EqualLevelMethod(method)
        check_positive_int("length", length)
        check_positive_float("equal_threshold", equal_threshold)
        check_positive_int("atr_period", atr_period)
        check_positive_float("tolerance_pct", tolerance_pct)
        df = self._df
        side = "high" if is_high else "low"

        if method is EqualLevelMethod.ATR_PIVOT:
            require_min_rows(
                df, max(length * 2 + 1, atr_period + 1), context=f"equal_{side}(method=atr_pivot)"
            )
            pivot_high, pivot_low = find_pivots(df["high"], df["low"], length)
            pivot = pivot_high if is_high else pivot_low
            groups = detect_equal_levels_atr_pivot(
                df, pivot, length, atr_period=atr_period, equal_threshold=equal_threshold, is_high=is_high
            )
        else:
            require_min_rows(df, 2, context=f"equal_{side}(method=pct_range)")
            price = df["high"] if is_high else df["low"]
            groups = detect_equal_levels_pct_range(df, price, tolerance_pct=tolerance_pct, is_high=is_high)

        if not include_mitigated:
            groups = [g for g in groups if not bool(g["mitigated"].iloc[0])]
        return groups

    def equal_high(
        self,
        length: int = 3,
        method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT,
        equal_threshold: float = 0.1,
        atr_period: int = 200,
        tolerance_pct: float = 0.003,
        include_mitigated: bool = False,
    ) -> list[pd.DataFrame]:
        """
        One DataFrame per matched equal-high group. `method=atr_pivot` compares
        consecutive same-`length` pivots with tolerance `equal_threshold * ATR(atr_period)`;
        `method=pct_range` compares all bars with `tolerance_pct` (ignores
        `length`/`equal_threshold`/`atr_period`). `length` defaults to 3 (not
        50 like the swing-structure methods) because equal highs/lows are a
        short-lookback concept distinct from swing structure.
        """
        return self._equal_side(length, method, equal_threshold, atr_period, tolerance_pct, include_mitigated, True)

    def equal_low(
        self,
        length: int = 3,
        method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT,
        equal_threshold: float = 0.1,
        atr_period: int = 200,
        tolerance_pct: float = 0.003,
        include_mitigated: bool = False,
    ) -> list[pd.DataFrame]:
        """Symmetric to `equal_high`, bearish tolerance direction."""
        return self._equal_side(length, method, equal_threshold, atr_period, tolerance_pct, include_mitigated, False)

    def equal_high_low(
        self,
        length: int = 3,
        method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT,
        equal_threshold: float = 0.1,
        atr_period: int = 200,
        tolerance_pct: float = 0.003,
        include_mitigated: bool = False,
    ) -> tuple[list[pd.DataFrame], list[pd.DataFrame]]:
        return (
            self.equal_high(length, method, equal_threshold, atr_period, tolerance_pct, include_mitigated),
            self.equal_low(length, method, equal_threshold, atr_period, tolerance_pct, include_mitigated),
        )

    # ---- BOS / CHoCH ----

    def bos_choch(self, length: int = 50, confluence_filter: bool = False) -> pd.DataFrame:
        """Rows at each bar where a BOS or CHoCH fires; columns `structure_type`, `direction`."""
        check_positive_int("length", length)
        require_min_rows(self._df, length * 2 + 1, context=f"bos_choch(length={length})")
        df = self._df
        pivot_high, pivot_low = find_pivots(df["high"], df["low"], length)
        events = track_structure_events(df, pivot_high, pivot_low, length, confluence_filter=confluence_filter)

        if events.empty:
            result = df.iloc[0:0].copy()
            result["structure_type"] = pd.Series(dtype=object)
            result["direction"] = pd.Series(dtype=int)
            return result

        positions = events["broken_bar_index"].to_numpy()
        result = df.iloc[positions].copy()
        result["structure_type"] = events["structure_type"].to_numpy()
        result["direction"] = events["direction"].to_numpy()
        return result

    # ---- Order blocks ----

    def _order_block_side(
        self,
        length: int,
        ob_mitigation: ObMitigation,
        atr_period: int,
        high_vol_multiplier: float,
        volatility_method: VolatilityMethod,
        confluence_filter: bool,
        include_mitigated: bool,
        direction_wanted: int,
    ) -> pd.DataFrame:
        ob_mitigation = ObMitigation(ob_mitigation)
        volatility_method = VolatilityMethod(volatility_method)
        check_positive_int("length", length)
        check_positive_int("atr_period", atr_period)
        check_positive_float("high_vol_multiplier", high_vol_multiplier)
        df = self._df
        require_min_rows(
            df, max(length * 2 + 1, atr_period + 1), context=f"order_block(length={length}, atr_period={atr_period})"
        )

        pivot_high, pivot_low = find_pivots(df["high"], df["low"], length)
        events = track_structure_events(df, pivot_high, pivot_low, length, confluence_filter=confluence_filter)
        events = events[events["direction"] == direction_wanted]

        parsed_high, parsed_low = parsed_high_low(
            df["high"],
            df["low"],
            df["close"],
            atr_period=atr_period,
            high_vol_multiplier=high_vol_multiplier,
            volatility_method=volatility_method,
        )
        obs = build_order_blocks(df, events, parsed_high, parsed_low)
        obs = mitigate_order_blocks(df, obs, mitigation=ob_mitigation)

        if obs.empty:
            result = df.iloc[0:0].copy()
            result["top"] = pd.Series(dtype=float)
            result["bottom"] = pd.Series(dtype=float)
            result["mitigated"] = pd.Series(dtype=bool)
            return result

        positions = obs["ob_bar_index"].to_numpy()
        result = df.iloc[positions].copy()
        result["top"] = obs["top"].to_numpy()
        result["bottom"] = obs["bottom"].to_numpy()
        result["mitigated"] = obs["mitigated"].to_numpy()
        if not include_mitigated:
            result = result[~result["mitigated"]]
        return result

    def bullish_order_block(
        self,
        length: int = 50,
        ob_mitigation: ObMitigation = ObMitigation.HIGH_LOW,
        atr_period: int = 200,
        high_vol_multiplier: float = 2.0,
        volatility_method: VolatilityMethod = VolatilityMethod.ATR,
        confluence_filter: bool = False,
        include_mitigated: bool = False,
    ) -> pd.DataFrame:
        """Row at the origin (extremum) bar of each bullish order block; columns `top`, `bottom`, `mitigated`."""
        return self._order_block_side(
            length, ob_mitigation, atr_period, high_vol_multiplier, volatility_method,
            confluence_filter, include_mitigated, 1,
        )

    def bearish_order_block(
        self,
        length: int = 50,
        ob_mitigation: ObMitigation = ObMitigation.HIGH_LOW,
        atr_period: int = 200,
        high_vol_multiplier: float = 2.0,
        volatility_method: VolatilityMethod = VolatilityMethod.ATR,
        confluence_filter: bool = False,
        include_mitigated: bool = False,
    ) -> pd.DataFrame:
        """Row at the origin (extremum) bar of each bearish order block; columns `top`, `bottom`, `mitigated`."""
        return self._order_block_side(
            length, ob_mitigation, atr_period, high_vol_multiplier, volatility_method,
            confluence_filter, include_mitigated, -1,
        )

    def order_blocks(
        self,
        length: int = 50,
        ob_mitigation: ObMitigation = ObMitigation.HIGH_LOW,
        atr_period: int = 200,
        high_vol_multiplier: float = 2.0,
        volatility_method: VolatilityMethod = VolatilityMethod.ATR,
        confluence_filter: bool = False,
        include_mitigated: bool = False,
    ) -> pd.DataFrame:
        """Bullish + bearish order blocks concatenated, with an added `direction` column."""
        bullish = self.bullish_order_block(
            length, ob_mitigation, atr_period, high_vol_multiplier, volatility_method, confluence_filter, include_mitigated
        ).copy()
        bullish["direction"] = 1
        bearish = self.bearish_order_block(
            length, ob_mitigation, atr_period, high_vol_multiplier, volatility_method, confluence_filter, include_mitigated
        ).copy()
        bearish["direction"] = -1
        return pd.concat([bullish, bearish]).sort_index()
