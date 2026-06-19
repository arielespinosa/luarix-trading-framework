import pandas as pd
from app.tradingview.constants import BEARISH_LEG, BULLISH_LEG


# =============================================================================
# Pine:
#
# leg(int size) =>
#     var leg = 0
#     newLegHigh = high[size] > ta.highest(size)
#     newLegLow  = low[size]  < ta.lowest(size)
#     if newLegHigh
#         leg := BEARISH_LEG
#     else if newLegLow
#         leg := BULLISH_LEG
#     leg
# =============================================================================

def compute_leg(high: pd.Series, low: pd.Series, size: int) -> pd.Series:
    """
    Literal translation of Pine: leg(int size)

    'high[size] > ta.highest(size)' means the bar from `size` bars ago has a
    higher high than any of the last `size` bars (current window, exclusive of
    the pivot bar) — i.e. it is a pivot high.

    Pine's `var leg` persists between bars, so this is computed iteratively.
    """
    n = len(high)
    result = [BEARISH_LEG] * n  # var leg = 0 (BEARISH_LEG)

    high_arr = high.to_numpy()
    low_arr = low.to_numpy()

    for i in range(size, n):
        # high[size] at bar i  → high_arr[i - size]
        # ta.highest(size) at bar i → max of high_arr[i-size+1 : i+1]
        window_high = high_arr[i - size + 1: i + 1]
        window_low = low_arr[i - size + 1: i + 1]

        new_leg_high = high_arr[i - size] > window_high.max()
        new_leg_low = low_arr[i - size] < window_low.min()

        if new_leg_high:
            result[i] = BEARISH_LEG
        elif new_leg_low:
            result[i] = BULLISH_LEG
        else:
            result[i] = result[i - 1]  # carry persistent state

    return pd.Series(result, index=high.index, dtype="int8")


# =============================================================================
# Pine:
#
# startOfNewLeg(int leg) => ta.change(leg) != 0
# =============================================================================

def start_of_new_leg(leg: pd.Series) -> pd.Series:
    """
    Literal translation of:
        startOfNewLeg(int leg) => ta.change(leg) != 0
    """
    return leg.diff() != 0


# =============================================================================
# Pine:
#
# startOfBearishLeg(int leg) => ta.change(leg) == -1
# =============================================================================

def start_of_bearish_leg(leg: pd.Series) -> pd.Series:
    """
    Literal translation of:
        startOfBearishLeg(int leg) => ta.change(leg) == -1

    Returns True on the bar where a pivot HIGH was confirmed (leg flipped from
    BULLISH_LEG to BEARISH_LEG).
    """
    return leg.diff() == -1


# =============================================================================
# Pine:
#
# startOfBullishLeg(int leg) => ta.change(leg) == +1
# =============================================================================

def start_of_bullish_leg(leg: pd.Series) -> pd.Series:
    """
    Literal translation of:
        startOfBullishLeg(int leg) => ta.change(leg) == 1

    Returns True on the bar where a pivot LOW was confirmed (leg flipped from
    BEARISH_LEG to BULLISH_LEG).
    """
    return leg.diff() == 1
