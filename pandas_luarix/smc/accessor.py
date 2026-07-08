import pandas as pd

from pandas_luarix._core.enums import EqualLevelMethod, LiquidityLevels
from pandas_luarix._core.fair_value_gaps import detect_fair_value_gaps, mark_filled_fvgs
from pandas_luarix._core.liquidity import detect_liquidity_sweeps
from pandas_luarix._core.validation import (
    check_non_negative_float,
    check_positive_int,
    require_min_rows,
    validate_ohlc_columns,
)
from pandas_luarix.structure.accessor import StructureAccessor


@pd.api.extensions.register_dataframe_accessor("smc")
class SMCAccessor:
    """Concepts built on top of `structure` primitives: liquidity sweeps, fair value gaps."""

    def __init__(self, df: pd.DataFrame):
        validate_ohlc_columns(df)
        self._df = df

    def _levels_table(self, structure_rows: pd.DataFrame, price_col: str) -> pd.DataFrame:
        if structure_rows.empty:
            return pd.DataFrame({"level_price": [], "origin_pos": []})
        positions = self._df.index.get_indexer(structure_rows.index)
        return pd.DataFrame({"level_price": structure_rows[price_col].to_numpy(), "origin_pos": positions})

    def _levels_table_from_groups(self, groups: list[pd.DataFrame], price_col: str) -> pd.DataFrame:
        if not groups:
            return pd.DataFrame({"level_price": [], "origin_pos": []})
        level_prices = []
        origin_positions = []
        for g in groups:
            level_prices.append(float(g[price_col].mean()))
            last_idx = g.index[-1]
            origin_positions.append(int(self._df.index.get_indexer([last_idx])[0]))
        return pd.DataFrame({"level_price": level_prices, "origin_pos": origin_positions})

    def liquidity_sweep(
        self,
        length: int = 50,
        levels: LiquidityLevels = LiquidityLevels.SWINGS,
        method: EqualLevelMethod = EqualLevelMethod.ATR_PIVOT,
        equal_threshold: float = 0.1,
        atr_period: int = 200,
        tolerance_pct: float = 0.003,
        max_confirmation_bars: int = 1,
    ) -> pd.DataFrame:
        """
        Detects a wick beyond a swing/equal level whose close comes back
        inside it within `max_confirmation_bars` bars — a stop hunt /
        liquidity grab. Builds on `structure` primitives.
        """
        levels = LiquidityLevels(levels)
        check_positive_int("length", length)
        check_positive_int("max_confirmation_bars", max_confirmation_bars)
        df = self._df
        structure = StructureAccessor(df)

        frames = []
        for is_high in (True, False):
            price_col = "high" if is_high else "low"

            if levels in (LiquidityLevels.SWINGS, LiquidityLevels.BOTH):
                rows = (
                    structure.swing_high(length=length, include_mitigated=True)
                    if is_high
                    else structure.swing_low(length=length, include_mitigated=True)
                )
                table = self._levels_table(rows, price_col)
                if not table.empty:
                    sweeps = detect_liquidity_sweeps(
                        df, table, level_price_col="level_price", origin_pos_col="origin_pos",
                        level_type="swing_high" if is_high else "swing_low",
                        is_high=is_high, max_confirmation_bars=max_confirmation_bars,
                    )
                    if not sweeps.empty:
                        frames.append(sweeps)

            if levels in (LiquidityLevels.EQUAL_HIGH_LOW, LiquidityLevels.BOTH):
                groups = (
                    structure.equal_high(
                        length=length, method=method, equal_threshold=equal_threshold,
                        atr_period=atr_period, tolerance_pct=tolerance_pct, include_mitigated=True,
                    )
                    if is_high
                    else structure.equal_low(
                        length=length, method=method, equal_threshold=equal_threshold,
                        atr_period=atr_period, tolerance_pct=tolerance_pct, include_mitigated=True,
                    )
                )
                table = self._levels_table_from_groups(groups, price_col)
                if not table.empty:
                    sweeps = detect_liquidity_sweeps(
                        df, table, level_price_col="level_price", origin_pos_col="origin_pos",
                        level_type="equal_high" if is_high else "equal_low",
                        is_high=is_high, max_confirmation_bars=max_confirmation_bars,
                    )
                    if not sweeps.empty:
                        frames.append(sweeps)

        if not frames:
            return pd.DataFrame(columns=["swept_level", "swept_level_type", "direction"])

        combined = pd.concat(frames).sort_index()
        result = df.loc[combined.index].copy()
        result["swept_level"] = combined["swept_level"].to_numpy()
        result["swept_level_type"] = combined["swept_level_type"].to_numpy()
        result["direction"] = combined["direction"].to_numpy()
        return result

    def fair_value_gaps(
        self,
        min_gap_atr_multiple: float = 0.0,
        atr_period: int = 200,
        include_filled: bool = False,
    ) -> pd.DataFrame:
        """
        Classic 3-candle gap. `min_gap_atr_multiple` (default 0.0, i.e. no
        size filter) discards gaps smaller than `min_gap_atr_multiple * ATR(atr_period)`.
        """
        check_non_negative_float("min_gap_atr_multiple", min_gap_atr_multiple)
        check_positive_int("atr_period", atr_period)
        df = self._df
        needed = max(3, atr_period + 1) if min_gap_atr_multiple > 0 else 3
        require_min_rows(df, needed, context="fair_value_gaps")

        fvgs = detect_fair_value_gaps(df, min_gap_atr_multiple=min_gap_atr_multiple, atr_period=atr_period)
        fvgs = mark_filled_fvgs(df, fvgs)

        if fvgs.empty:
            result = df.iloc[0:0].copy()
            result["top"] = pd.Series(dtype=float)
            result["bottom"] = pd.Series(dtype=float)
            result["direction"] = pd.Series(dtype=int)
            result["filled"] = pd.Series(dtype=bool)
            return result

        result = df.loc[fvgs.index].copy()
        result["top"] = fvgs["top"].to_numpy()
        result["bottom"] = fvgs["bottom"].to_numpy()
        result["direction"] = fvgs["direction"].to_numpy()
        result["filled"] = fvgs["filled"].to_numpy()
        if not include_filled:
            result = result[~result["filled"]]
        return result
