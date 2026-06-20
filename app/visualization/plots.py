import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import pandas as pd
from typing import Optional
import matplotlib.patches as patches
import matplotlib.patches as mpatches
from app.tradingview.types import StructureType, Direction, PivotType
import numpy as np



def _plot_candles(
    ax,
    df: pd.DataFrame,
    up_color: str = 'green',
    down_color: str = 'red'
):
    """
    Función auxiliar para plotear velas OHLC.
    
    Args:
        ax: Eje de matplotlib
        df: DataFrame con datos OHLCV
        up_color: Color para velas alcistas
        down_color: Color para velas bajistas
    """
    width = 0.6
    
    for pos, (date_idx, row) in enumerate(df.iterrows()):
        open_price = row['open']
        high_price = row['high']
        low_price = row['low']
        close_price = row['close']
        
        # Determinar color
        color = up_color if close_price >= open_price else down_color
        
        # Mecha (high - low)
        ax.plot([pos, pos], [low_price, high_price], color=color, linewidth=0.8)
        
        # Cuerpo (open - close)
        body_height = abs(close_price - open_price)
        body_bottom = min(open_price, close_price)
        
        rect = patches.Rectangle(
            (pos - width/2, body_bottom),
            width,
            body_height,
            facecolor=color,
            edgecolor=color,
            linewidth=1
        )
        ax.add_patch(rect)


def plot_bos_choch(
    df: pd.DataFrame,
    events: list,
    swings: list | None = None,
    title: str = "BOS / CHoCH",
    figsize: tuple = (16, 8),
    save_to: Optional[str] = None,
) -> None:
    """
    Plotea BOS / CHoCH desde SMCResult.structure_events (List[StructureEvent]).

    Acepta la salida directa de SMCIndicator().run(df).structure_events.

    Cada evento dibuja una línea horizontal desde el pivot roto hasta la vela de
    confirmación. Los eventos internos se muestran con línea discontinua más fina.

    Colores:
        BOS  bullish → #00c853, BOS  bearish → #d50000
        CHoCH bullish → #00bcd4, CHoCH bearish → #ff6f00

    Args:
        df:      DataFrame OHLCV con índice posicional 0-based.
        events:  List[StructureEvent] de SMCResult.structure_events.
        swings:  Lista de SwingPoint (opcional, zigzag).
        title:   Título del gráfico.
        figsize: Tamaño de la figura.
        save_to: Ruta para guardar; None muestra en pantalla.
    """
  
    _BOS_BULL_COLOR   = "#00c853"
    _BOS_BEAR_COLOR   = "#d50000"
    _CHOCH_BULL_COLOR = "#00bcd4"
    _CHOCH_BEAR_COLOR = "#ff6f00"
    _SWING_HIGH_COLOR = "#f57f17"
    _SWING_LOW_COLOR  = "#6a1b9a"

    def _color(ev) -> str:
        if ev.structure == StructureType.BOS:
            return _BOS_BULL_COLOR if ev.direction == Direction.BULLISH else _BOS_BEAR_COLOR
        return _CHOCH_BULL_COLOR if ev.direction == Direction.BULLISH else _CHOCH_BEAR_COLOR

    fig, ax = plt.subplots(figsize=figsize)
    _plot_candles(ax, df)

    price_range  = df["high"].max() - df["low"].min()
    label_offset = price_range * 0.016

    # ── Swings (zigzag) ──────────────────────────────────────────────
    if swings:
        sorted_swings = sorted(swings, key=lambda s: s.pivot.index)
        xs = [s.pivot.index for s in sorted_swings]
        ys = [s.pivot.price for s in sorted_swings]
        ax.plot(xs, ys, color="#90a4ae", linewidth=1.0, linestyle="-", alpha=0.55, zorder=2)
        highs = [(s.pivot.index, s.pivot.price) for s in sorted_swings if s.pivot.pivot_type == PivotType.HIGH]
        lows  = [(s.pivot.index, s.pivot.price) for s in sorted_swings if s.pivot.pivot_type == PivotType.LOW]
        if highs:
            hx, hy = zip(*highs)
            ax.scatter(hx, hy, color=_SWING_HIGH_COLOR, marker="v", s=80,
                       zorder=6, edgecolors="white", linewidths=0.5, label=f"Swing HIGH ({len(highs)})")
        if lows:
            lx, ly = zip(*lows)
            ax.scatter(lx, ly, color=_SWING_LOW_COLOR, marker="^", s=80,
                       zorder=6, edgecolors="white", linewidths=0.5, label=f"Swing LOW ({len(lows)})")

    # ── Eventos BOS / CHoCH ──────────────────────────────────────────
    seen_labels: set[str] = set()

    for ev in events:
        x0    = ev.pivot.bar_index
        x1    = ev.broken_index
        price = ev.pivot.level
        is_bos  = ev.structure == StructureType.BOS
        is_bull = ev.direction == Direction.BULLISH
        color   = _color(ev)

        # Internals: línea discontinua, ligeramente más fina
        if ev.internal:
            ls, lw, alpha = "--", 1.2, 0.75
            marker_size   = 60
        else:
            ls, lw, alpha = ("-" if is_bos else "--"), 2.0, 0.95
            marker_size   = 120

        label = ("BOS ↑" if is_bull else "BOS ↓") if is_bos else ("CHoCH ↑" if is_bull else "CHoCH ↓")
        line_kw = {"label": label} if label not in seen_labels else {}
        ax.plot([x0, x1], [price, price], color=color, linestyle=ls, linewidth=lw,
                alpha=alpha, zorder=5, **line_kw)
        seen_labels.add(label)

        marker = ("^" if is_bull else "v") if is_bos else "D"
        ax.scatter(x1, price, color=color, marker=marker, s=marker_size,
                   zorder=7, edgecolors="white", linewidths=0.6, alpha=alpha)

        y_offset = label_offset if is_bull else -label_offset
        ax.annotate(label, xy=(x1, price), xytext=(x1 + 0.5, price + y_offset),
                    fontsize=7, color=color, fontweight="bold", alpha=alpha)

    # ── Leyenda ───────────────────────────────────────────────────────
    legend_handles = [
        mpatches.Patch(facecolor=_BOS_BULL_COLOR,   label="BOS ↑"),
        mpatches.Patch(facecolor=_BOS_BEAR_COLOR,   label="BOS ↓"),
        mpatches.Patch(facecolor=_CHOCH_BULL_COLOR, label="CHoCH ↑"),
        mpatches.Patch(facecolor=_CHOCH_BEAR_COLOR, label="CHoCH ↓"),
    ]
    ax.legend(handles=legend_handles, loc="upper left", fontsize=8, framealpha=0.8)

    n_bos   = sum(1 for e in events if e.structure == StructureType.BOS)
    n_choch = len(events) - n_bos
    n_sw    = sum(1 for e in events if not e.internal)
    n_in    = sum(1 for e in events if e.internal)
    ax.set_title(
        f"{title}  —  BOS:{n_bos} CHoCH:{n_choch}  (swing:{n_sw} internal:{n_in})",
        fontsize=13,
    )
    ax.set_xlabel("Candle index")
    ax.set_ylabel("Price")
    ax.grid(True, alpha=0.2)
    plt.tight_layout()

    if save_to:
        fig.savefig(save_to)
    else:
        plt.show()

    plt.close()
    del fig, ax

def plot_smc_order_blocks(
    df,
    swing_obs: list,
    internal_obs: list | None = None,
    title: str = "Order Blocks",
    figsize: tuple = (16, 8),
    save_to=None,
    x_start: int | None = None,
    x_end: int | None = None,
) -> None:
    """
    Plotea Order Blocks de SMCResult (swing_order_blocks / internal_order_blocks).

    Acepta la salida directa de SMCIndicator().run(df).swing_order_blocks.
    Cada OB se dibuja como un rectangulo desde su barra de origen hasta el ultimo
    bar visible. OBs mitigados aparecen mas transparentes con borde punteado.

    Swing OBs: prominentes (alpha 0.28)   Internal OBs: sutiles (alpha 0.12)
    Bullish -> steelblue,  Bearish -> tomato
    """
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches

    fig, ax = plt.subplots(figsize=figsize)
    _plot_candles(ax, df)

    last_idx = x_end if x_end is not None else len(df) - 1

    def _draw_obs(obs, alpha_active: float, alpha_mitigated: float) -> None:
        for ob in obs:
            x0 = ob.bar_index
            if x_start is not None and x0 < x_start:
                x0 = x_start - 1
            width = last_idx - x0
            if width <= 0:
                continue
            is_bull = ob.direction == 1
            color   = "steelblue" if is_bull else "tomato"
            alpha   = alpha_mitigated if ob.mitigated else alpha_active
            ls      = "--" if ob.mitigated else "-"
            rect = mpatches.Rectangle(
                (x0, ob.bottom), width, ob.top - ob.bottom,
                linewidth=1.1, edgecolor=color, facecolor=color,
                linestyle=ls, alpha=alpha, zorder=3,
            )
            ax.add_patch(rect)
            ax.hlines(
                (ob.top + ob.bottom) / 2, x0, last_idx,
                colors=color, linewidths=0.7, linestyles=":", alpha=alpha * 0.8,
            )

    _draw_obs(internal_obs or [], alpha_active=0.12, alpha_mitigated=0.06)
    _draw_obs(swing_obs, alpha_active=0.28, alpha_mitigated=0.11)

    if x_start is not None or x_end is not None:
        ax.set_xlim(
            (x_start - 1) if x_start is not None else -1,
            last_idx + 1,
        )

    n_sw = len(swing_obs)
    n_in = len(internal_obs) if internal_obs else 0
    legend_handles = [
        mpatches.Patch(facecolor="steelblue", alpha=0.5, label="OB Bullish"),
        mpatches.Patch(facecolor="tomato",    alpha=0.5, label="OB Bearish"),
    ]
    ax.legend(handles=legend_handles, loc="upper left", fontsize=8, framealpha=0.8)
    ax.set_title(f"{title}  --  swing:{n_sw}  internal:{n_in}", fontsize=13)
    ax.set_xlabel("Candle index")
    ax.set_ylabel("Price")
    ax.grid(True, alpha=0.2)
    plt.tight_layout()

    if save_to:
        fig.savefig(save_to)
    else:
        plt.show()

    plt.close()
    del fig, ax

def plot_smc_swing_points(
    df,
    result,
    config=None,
    title: str = "Swing Points",
    figsize: tuple = (16, 8),
    save_to=None,
    x_start: int | None = None,
    x_end: int | None = None,
) -> None:
    """
    Plotea los swing highs y lows detectados por SMCIndicator.

    Acepta SMCResult y SMCConfig (para saber swing_length e internal_length).
    Los pivots se marcan en su barra real (confirmacion - swing_length).
    Conecta los puntos con un zigzag para ver la estructura de mercado.

    Swing highs -> triangulo bajista naranja
    Swing lows  -> triangulo alcista morado
    """
    import math
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches

    sw = config.swing_length   if config else 50
    il = config.internal_length if config else 5

    signals = result.signals
    n = len(signals)

    # --- swing pivots (real bar = confirmation - sw) ----------------------
    sw_highs = [
        (i - sw, price)
        for i, price in enumerate(signals["swing_pivot_high"])
        if not math.isnan(price) and i >= sw
    ]
    sw_lows = [
        (i - sw, price)
        for i, price in enumerate(signals["swing_pivot_low"])
        if not math.isnan(price) and i >= sw
    ]

    # --- internal pivots --------------------------------------------------
    in_highs = [
        (i - il, price)
        for i, price in enumerate(signals["internal_pivot_high"])
        if not math.isnan(price) and i >= il
    ]
    in_lows = [
        (i - il, price)
        for i, price in enumerate(signals["internal_pivot_low"])
        if not math.isnan(price) and i >= il
    ]

    fig, ax = plt.subplots(figsize=figsize)
    _plot_candles(ax, df)

    _SW_HIGH_COLOR = "#f57f17"
    _SW_LOW_COLOR  = "#6a1b9a"
    _IN_HIGH_COLOR = "#ffcc80"
    _IN_LOW_COLOR  = "#ce93d8"

    # zigzag swing
    all_sw = sorted(sw_highs + sw_lows, key=lambda p: p[0])
    if len(all_sw) >= 2:
        zx = [p[0] for p in all_sw]
        zy = [p[1] for p in all_sw]
        ax.plot(zx, zy, color="#90a4ae", linewidth=0.9, linestyle="-",
                alpha=0.5, zorder=2)

    # zigzag internal
    all_in = sorted(in_highs + in_lows, key=lambda p: p[0])
    if len(all_in) >= 2:
        zx = [p[0] for p in all_in]
        zy = [p[1] for p in all_in]
        ax.plot(zx, zy, color="#b0bec5", linewidth=0.6, linestyle="--",
                alpha=0.35, zorder=2)

    # markers swing
    if sw_highs:
        hx, hy = zip(*sw_highs)
        ax.scatter(hx, hy, color=_SW_HIGH_COLOR, marker="v", s=90,
                   zorder=6, edgecolors="white", linewidths=0.5,
                   label=f"Swing HIGH ({len(sw_highs)})")
    if sw_lows:
        lx, ly = zip(*sw_lows)
        ax.scatter(lx, ly, color=_SW_LOW_COLOR, marker="^", s=90,
                   zorder=6, edgecolors="white", linewidths=0.5,
                   label=f"Swing LOW ({len(sw_lows)})")

    # markers internal (smaller)
    if in_highs:
        hx, hy = zip(*in_highs)
        ax.scatter(hx, hy, color=_IN_HIGH_COLOR, marker="v", s=40,
                   zorder=5, edgecolors="none", alpha=0.7,
                   label=f"Internal HIGH ({len(in_highs)})")
    if in_lows:
        lx, ly = zip(*in_lows)
        ax.scatter(lx, ly, color=_IN_LOW_COLOR, marker="^", s=40,
                   zorder=5, edgecolors="none", alpha=0.7,
                   label=f"Internal LOW ({len(in_lows)})")

    if x_start is not None or x_end is not None:
        last_idx = x_end if x_end is not None else len(df) - 1
        ax.set_xlim(
            (x_start - 1) if x_start is not None else -1,
            last_idx + 1,
        )

    ax.legend(loc="upper left", fontsize=8, framealpha=0.8)
    ax.set_title(
        f"{title}  --  swing H/L: {len(sw_highs)}/{len(sw_lows)}"
        f"  internal H/L: {len(in_highs)}/{len(in_lows)}",
        fontsize=13,
    )
    ax.set_xlabel("Candle index")
    ax.set_ylabel("Price")
    ax.grid(True, alpha=0.2)
    plt.tight_layout()

    if save_to:
        fig.savefig(save_to)
    else:
        plt.show()

    plt.close()
    del fig, ax

def plot_smc_strong_weak_hl(
    df,
    result,
    swing_only: bool = True,
    title: str = "Strong / Weak Highs & Lows",
    figsize: tuple = (16, 8),
    save_to=None,
    x_start: int | None = None,
    x_end: int | None = None,
) -> None:
    """
    Replica el comportamiento de LuxAlgo 'drawHighLowSwings()'.

    Pine Script:
        topLabel.set_text(    swingTrend.bias == BEARISH ? 'Strong High' : 'Weak High')
        bottomLabel.set_text( swingTrend.bias == BULLISH ? 'Strong Low'  : 'Weak Low')

    trailing.top    = max(high) acumulado DESDE el ultimo bullish break (se resetea)
    trailing.bottom = min(low)  acumulado DESDE el ultimo bearish break (se resetea)

    Se reconstruye desde result.structure_events + df sin tocar el algoritmo.
    """

    highs = df["high"].to_numpy(dtype=float)
    lows  = df["low"].to_numpy(dtype=float)
    last_idx = x_end if x_end is not None else len(df) - 1

    # --- Reconstruir swingTrend y epochs de trailing desde structure_events ---
    sw_events = sorted(
        [ev for ev in result.structure_events if not ev.internal],
        key=lambda e: e.broken_index,
    )

    epochs_bull = [0]   # inician tracking de trailing.top  (resetea en bullish break)
    epochs_bear = [0]   # inician tracking de trailing.bottom (resetea en bearish break)
    current_trend = None

    for ev in sw_events:
        b = ev.broken_index
        if ev.direction == Direction.BULLISH:
            epochs_bull.append(b)
            current_trend = Direction.BULLISH
        else:
            epochs_bear.append(b)
            current_trend = Direction.BEARISH

    # --- Trailing top: max high desde el ultimo bullish break ---
    bull_start = epochs_bull[-1]
    rel_top    = int(np.argmax(highs[bull_start:]))
    top_bar    = bull_start + rel_top
    top_price  = highs[top_bar]

    # --- Trailing bottom: min low desde el ultimo bearish break ---
    bear_start = epochs_bear[-1]
    rel_bot    = int(np.argmin(lows[bear_start:]))
    bot_bar    = bear_start + rel_bot
    bot_price  = lows[bot_bar]

    # --- Clasificar segun trend actual ---
    top_is_strong = current_trend == Direction.BEARISH
    bot_is_strong = current_trend == Direction.BULLISH
    top_label = "Strong High" if top_is_strong else "Weak High"
    bot_label = "Strong Low"  if bot_is_strong else "Weak Low"
    top_color = "#d50000" if top_is_strong else "#ef9a9a"
    bot_color = "#00c853" if bot_is_strong else "#a5d6a7"

    fig, ax = plt.subplots(figsize=figsize)
    _plot_candles(ax, df)

    # --- Lineas horizontales que se extienden hasta el borde derecho ---
    ax.hlines(top_price, top_bar, last_idx,
              colors=top_color, linewidths=1.8, linestyles="-", zorder=6)
    ax.annotate(
        top_label, xy=(last_idx, top_price),
        xytext=(last_idx - 1, top_price),
        fontsize=8, color=top_color, fontweight="bold",
        ha="right", va="bottom",
    )
    ax.scatter([top_bar], [top_price], color=top_color, marker="v",
               s=100, zorder=7, edgecolors="white", linewidths=0.5)

    ax.hlines(bot_price, bot_bar, last_idx,
              colors=bot_color, linewidths=1.8, linestyles="-", zorder=6)
    ax.annotate(
        bot_label, xy=(last_idx, bot_price),
        xytext=(last_idx - 1, bot_price),
        fontsize=8, color=bot_color, fontweight="bold",
        ha="right", va="top",
    )
    ax.scatter([bot_bar], [bot_price], color=bot_color, marker="^",
               s=100, zorder=7, edgecolors="white", linewidths=0.5)

    if x_start is not None or x_end is not None:
        ax.set_xlim(
            (x_start - 1) if x_start is not None else -1,
            last_idx + 1,
        )

    legend_handles = [
        mpatches.Patch(facecolor="#d50000", label="Strong High"),
        mpatches.Patch(facecolor="#00c853", label="Strong Low"),
        mpatches.Patch(facecolor="#ef9a9a", label="Weak High"),
        mpatches.Patch(facecolor="#a5d6a7", label="Weak Low"),
    ]
    ax.legend(handles=legend_handles, loc="upper left", fontsize=8, framealpha=0.8)
    ax.set_title(
        f"{title}  --  {top_label} @ {top_price:.2f}  |  {bot_label} @ {bot_price:.2f}",
        fontsize=13,
    )
    ax.set_xlabel("Candle index")
    ax.set_ylabel("Price")
    ax.grid(True, alpha=0.2)
    plt.tight_layout()

    if save_to:
        fig.savefig(save_to)
    else:
        plt.show()

    plt.close()
    del fig, ax

def plot_smc_equal_hl(
    df,
    result,
    title: str = "Equal Highs / Lows",
    figsize: tuple = (16, 8),
    save_to=None,
    x_start: int | None = None,
    x_end: int | None = None,
) -> None:
    """
    Plotea Equal Highs (EQH) y Equal Lows (EQL) detectados por SMCIndicator.

    Acepta result.equal_highs y result.equal_lows (List[EqualLevel]).
    Cada nivel se dibuja como linea discontinua horizontal entre los dos pivots.

    EQH -> rojo  (doble techo, resistencia)
    EQL -> verde (doble suelo, soporte)
    """
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches

    fig, ax = plt.subplots(figsize=figsize)
    _plot_candles(ax, df)

    last_idx = x_end if x_end is not None else len(df) - 1

    _EQH_COLOR = "#d50000"
    _EQL_COLOR = "#00c853"

    def _draw(levels, color, label_text) -> None:
        for lv in levels:
            x0 = lv.first_index
            x1 = lv.second_index
            p  = lv.price

            ax.plot([x0, x1], [p, p],
                    color=color, linewidth=1.4, linestyle="--",
                    alpha=0.85, zorder=5)
            ax.scatter([x0, x1], [p, p],
                       color=color, s=55, zorder=6,
                       edgecolors="white", linewidths=0.5, alpha=0.9)
            ax.annotate(
                label_text, xy=(x1, p),
                xytext=(x1 + 0.6, p),
                fontsize=7, color=color, fontweight="bold", va="center",
            )

    _draw(result.equal_highs, _EQH_COLOR, "EQH")
    _draw(result.equal_lows,  _EQL_COLOR, "EQL")

    if x_start is not None or x_end is not None:
        ax.set_xlim(
            (x_start - 1) if x_start is not None else -1,
            last_idx + 1,
        )

    n_eqh = len(result.equal_highs)
    n_eql = len(result.equal_lows)
    legend_handles = [
        mpatches.Patch(facecolor=_EQH_COLOR, alpha=0.7, label=f"EQH ({n_eqh})"),
        mpatches.Patch(facecolor=_EQL_COLOR, alpha=0.7, label=f"EQL ({n_eql})"),
    ]
    ax.legend(handles=legend_handles, loc="upper left", fontsize=8, framealpha=0.8)
    ax.set_title(f"{title}  --  EQH:{n_eqh}  EQL:{n_eql}", fontsize=13)
    ax.set_xlabel("Candle index")
    ax.set_ylabel("Price")
    ax.grid(True, alpha=0.2)
    plt.tight_layout()

    if save_to:
        fig.savefig(save_to)
    else:
        plt.show()

    plt.close()
    del fig, ax
