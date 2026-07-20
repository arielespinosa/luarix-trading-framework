import numpy as np
import pandas as pd

from pandas_luarix._core.volatility import compute_atr


def _is_mitigated_after(close: np.ndarray, level: float, after_pos: int, *, is_high: bool) -> bool:
    seg = close[after_pos + 1 :]
    if len(seg) == 0:
        return False
    return bool((seg > level).any()) if is_high else bool((seg < level).any())


def detect_equal_levels_atr_pivot(
    df: pd.DataFrame,
    pivot_series: pd.Series,
    length: int,
    *,
    atr_period: int = 200,
    equal_threshold: float = 0.1,
    is_high: bool,
) -> list[pd.DataFrame]:
    """
    Compares each confirmed pivot only to the immediately preceding pivot of
    the same type (single-slot persistent state, matches the reference).
    Tolerance = equal_threshold * ATR(atr_period) at the confirming bar.
    """
    average_true_range = compute_atr(df["high"], df["low"], df["close"], period=atr_period)
    close = df["close"].to_numpy()
    positions = np.flatnonzero(~pivot_series.isna())

    groups: list[pd.DataFrame] = []
    prev_pos = None
    prev_level = None
    for pos in positions:
        level = pivot_series.iloc[pos]
        if prev_pos is not None:
            threshold = equal_threshold * average_true_range.iloc[pos]
            if not np.isnan(threshold) and abs(level - prev_level) < threshold:
                origin_prev = prev_pos - length
                origin_curr = pos - length
                if origin_prev >= 0 and origin_curr >= 0:
                    idx = df.index[[origin_prev, origin_curr]]
                    group_df = df.loc[idx].copy()
                    mitigated = _is_mitigated_after(close, level, origin_curr, is_high=is_high)
                    group_df["mitigated"] = mitigated
                    groups.append(group_df)
        prev_pos = pos
        prev_level = level
    return groups


def detect_equal_levels_pct_range(
    df: pd.DataFrame,
    price: pd.Series,
    *,
    tolerance_pct: float = 0.003,
    is_high: bool,
) -> list[pd.DataFrame]:
    """
    Compares ALL bars pairwise (not just pivots), greedy left-to-right
    grouping; a level is invalidated (stops extending the group) once price
    trades decisively beyond it.
    """
    values = price.to_numpy()
    close = df["close"].to_numpy()
    n = len(values)
    used = np.zeros(n, dtype=bool)
    groups: list[pd.DataFrame] = []

    for i in range(n):
        if used[i]:
            continue
        level = values[i]
        members = [i]
        for j in range(i + 1, n):
            exceeded = values[j] > level * (1 + tolerance_pct) if is_high else values[j] < level * (1 - tolerance_pct)
            if exceeded:
                break
            close_enough = abs(values[j] - level) / abs(level) <= tolerance_pct if level != 0 else values[j] == 0
            if close_enough and not used[j]:
                members.append(j)

        if len(members) > 1:
            for m in members:
                used[m] = True
            idx = df.index[members]
            group_df = df.loc[idx].copy()
            mitigated = _is_mitigated_after(close, level, members[-1], is_high=is_high)
            group_df["mitigated"] = mitigated
            groups.append(group_df)

    return groups
