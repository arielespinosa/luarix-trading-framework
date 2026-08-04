"""
plotting.py

Visualization utilities for SMC indicator output.
"""

from __future__ import annotations

from typing import List, Optional

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import Rectangle
import numpy as np
import pandas as pd

from app.tradingview.types import Direction, TrendZone


# TradingView-style palette
_TV_BG       = "#131722"
_TV_GRID     = "#1e222d"
_TV_BORDER   = "#363c4e"
_TV_TEXT     = "#b2b5be"
_GREEN       = "#089981"
_RED         = "#F23645"
_NEUTRAL_UP  = "#26a69a"   # used for bars outside any trend zone (up candle)
_NEUTRAL_DN  = "#ef5350"   # used for bars outside any trend zone (down candle)


def plot_trend_candles(
    df: pd.DataFrame,
    trends: List[TrendZone],
    ax: Optional[plt.Axes] = None,
    figsize: tuple = (20, 8),
    title: Optional[str] = None,
) -> plt.Figure:
    """
    Candlestick chart with candles colored by internal trend zone.

    Green = bullish internal trend zone
    Red   = bearish internal trend zone

    Equivalent to Pine Script's "Color Candles" option:
        candleColor = internalTrend.bias == BULLISH ? bullishColor : bearishColor
        plotcandle(..., color=candleColor, wickcolor=candleColor, bordercolor=candleColor)

    Args:
        df:      OHLCV DataFrame (same one passed to SMCIndicator.run)
        trends:  result.trends from SMCResult
        ax:      Optional existing Axes to draw on
        figsize: Figure size when creating a new figure
        title:   Chart title (defaults to "SMC – Color Candles")

    Returns:
        matplotlib Figure
    """
    _df = df.copy()
    _df.columns = [c.lower() for c in _df.columns]

    opens  = _df["open"].to_numpy(dtype=float)
    highs  = _df["high"].to_numpy(dtype=float)
    lows   = _df["low"].to_numpy(dtype=float)
    closes = _df["close"].to_numpy(dtype=float)
    n = len(_df)

    # ------------------------------------------------------------------
    # Build per-bar color from trend zones
    # ------------------------------------------------------------------
    bar_color = np.empty(n, dtype=object)

    # Default: neutral up/down (bars outside any confirmed trend zone)
    for i in range(n):
        bar_color[i] = _NEUTRAL_UP if closes[i] >= opens[i] else _NEUTRAL_DN

    # Override with zone colors
    for zone in trends:
        color = _GREEN if zone.direction == Direction.BULLISH else _RED
        start = max(zone.start_index, 0)
        end   = min(zone.end_index, n - 1)
        for i in range(start, end + 1):
            bar_color[i] = color

    # ------------------------------------------------------------------
    # Figure / axes setup
    # ------------------------------------------------------------------
    if ax is None:
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.get_figure()

    fig.patch.set_facecolor(_TV_BG)
    ax.set_facecolor(_TV_BG)

    for spine in ax.spines.values():
        spine.set_color(_TV_BORDER)

    ax.tick_params(colors=_TV_TEXT, labelsize=8)
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")

    # ------------------------------------------------------------------
    # Draw candles
    # ------------------------------------------------------------------
    candle_width = 0.6
    min_body_pct = 0.0005  # minimum body height (0.05 % of close) for doji

    for i in range(n):
        color = bar_color[i]
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]

        body_lo = min(o, c)
        body_hi = max(o, c)
        body_h  = max(body_hi - body_lo, c * min_body_pct)

        # Body rectangle
        rect = Rectangle(
            xy=(i - candle_width / 2, body_lo),
            width=candle_width,
            height=body_h,
            facecolor=color,
            edgecolor=color,
            linewidth=0,
            zorder=2,
        )
        ax.add_patch(rect)

        # Wick (high / low)
        ax.plot(
            [i, i], [l, h],
            color=color,
            linewidth=0.8,
            zorder=1,
            solid_capstyle="round",
        )

    # ------------------------------------------------------------------
    # Axis limits and grid
    # ------------------------------------------------------------------
    price_pad = (highs.max() - lows.min()) * 0.02
    ax.set_xlim(-1, n)
    ax.set_ylim(lows.min() - price_pad, highs.max() + price_pad)

    ax.grid(axis="y", color=_TV_GRID, linewidth=0.5, zorder=0)

    # ------------------------------------------------------------------
    # X-axis labels
    # ------------------------------------------------------------------
    if hasattr(_df.index, "strftime"):
        step = max(1, n // 12)
        tick_pos = list(range(0, n, step))
        ax.set_xticks(tick_pos)
        ax.set_xticklabels(
            [_df.index[i].strftime("%Y-%m-%d") for i in tick_pos],
            rotation=30,
            ha="right",
            color=_TV_TEXT,
            fontsize=7,
        )
    else:
        step = max(1, n // 12)
        tick_pos = list(range(0, n, step))
        ax.set_xticks(tick_pos)
        ax.set_xticklabels(tick_pos, color=_TV_TEXT, fontsize=7)

    # ------------------------------------------------------------------
    # Legend and title
    # ------------------------------------------------------------------
    legend_handles = [
        mpatches.Patch(facecolor=_GREEN, label="Bullish trend"),
        mpatches.Patch(facecolor=_RED,   label="Bearish trend"),
    ]
    ax.legend(
        handles=legend_handles,
        loc="upper left",
        facecolor=_TV_BG,
        edgecolor=_TV_BORDER,
        labelcolor=_TV_TEXT,
        fontsize=8,
        framealpha=0.8,
    )

    ax.set_title(
        title or "SMC – Color Candles (internal trend)",
        color=_TV_TEXT,
        fontsize=10,
        pad=8,
    )

    fig.tight_layout()
    plt.show()
    return fig
