from __future__ import annotations

import matplotlib.gridspec as gridspec
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import pandas as pd

from app.tradingview.bbands import bb50
from app.tradingview.stochastic_oscillator import stochastic_oscillator

_BG        = "#131722"
_TEXT      = "#d1d4dc"
_GRID      = "#1e2130"
_UP        = "#26a69a"
_DOWN      = "#ef5350"
_BB_MID    = "#f0b429"
_BB_BAND   = "#2962ff"
_STOCH_K   = "#2196f3"
_STOCH_D   = "#ff6f00"
_ENTRY_CLR = "#00e676"
_TP_CLR    = "#00c853"
_SL_CLR    = "#d50000"
_OB_CLR    = "#1565c0"
_EQL_CLR   = "#ff9800"
_EVENT_CLR = {"signal": "#f0b429", "fill": "#00e676", "exit": "#ef5350"}


def _style_ax(ax, title: str = ""):
    ax.set_facecolor(_BG)
    ax.tick_params(colors=_TEXT, labelsize=7)
    for spine in ax.spines.values():
        spine.set_edgecolor(_GRID)
    ax.yaxis.label.set_color(_TEXT)
    ax.xaxis.label.set_color(_TEXT)
    if title:
        ax.set_title(title, color=_TEXT, fontsize=9, pad=4)
    ax.grid(True, color=_GRID, linewidth=0.4, linestyle="--")


def _plot_candles(ax, df: pd.DataFrame):
    width = 0.6
    for pos, (_, row) in enumerate(df.iterrows()):
        color = _UP if row["close"] >= row["open"] else _DOWN
        ax.plot([pos, pos], [row["low"], row["high"]], color=color, linewidth=0.7)
        body_h = abs(row["close"] - row["open"]) or (row["high"] - row["low"]) * 0.01
        rect = patches.Rectangle(
            (pos - width / 2, min(row["open"], row["close"])),
            width, body_h,
            facecolor=color, edgecolor=color, linewidth=0.5,
        )
        ax.add_patch(rect)


def _plot_bb50(ax, df: pd.DataFrame):
    if "bb_upper" not in df.columns:
        return
    xs = range(len(df))
    ax.plot(xs, df["bb_upper"].values, color=_BB_BAND, linewidth=0.8, label="BB50 upper")
    ax.plot(xs, df["bb_mid"].values,   color=_BB_MID,  linewidth=0.9, label="BB50 mid", linestyle="--")
    ax.plot(xs, df["bb_lower"].values, color=_BB_BAND, linewidth=0.8, label="BB50 lower")
    ax.fill_between(xs, df["bb_upper"].values, df["bb_lower"].values, color=_BB_BAND, alpha=0.05)


def _plot_stoch(ax, df: pd.DataFrame):
    if "slow_k" not in df.columns:
        return
    xs = range(len(df))
    ax.plot(xs, df["slow_k"].values, color=_STOCH_K, linewidth=0.8, label="%K")
    ax.plot(xs, df["fast_d"].values, color=_STOCH_D, linewidth=0.8, label="%D", linestyle="--")
    ax.axhline(80, color=_DOWN, linewidth=0.6, linestyle=":")
    ax.axhline(20, color=_UP,   linewidth=0.6, linestyle=":")
    ax.fill_between(xs, 80, 100, color=_DOWN, alpha=0.05)
    ax.fill_between(xs, 0, 20,   color=_UP,   alpha=0.05)
    ax.set_ylim(0, 100)


def _find_window(df: pd.DataFrame, dt_str: str, window: int) -> tuple[pd.DataFrame, int]:
    """Returns (slice_df, event_x_position_in_slice)."""
    df = df.copy()
    df["_dt"] = pd.to_datetime(df["date"], utc=True).dt.tz_localize(None)
    event_dt = pd.to_datetime(dt_str)
    idx = (df["_dt"] - event_dt).abs().idxmin()
    pos = df.index.get_loc(idx)
    half = window // 2
    start = max(0, pos - half)
    end   = min(len(df), pos + half)
    sliced = df.iloc[start:end].reset_index(drop=True)
    event_x = pos - start
    return sliced, event_x


def _hline(ax, price: float, color: str, label: str, n: int):
    ax.axhline(price, color=color, linewidth=0.9, linestyle="--", alpha=0.9)
    ax.text(n - 1, price, f" {label} {price:.1f}", color=color, fontsize=6,
            va="bottom", ha="right")


def _event_vline(ax, x: int, color: str, label: str):
    ax.axvline(x, color=color, linewidth=1.2, linestyle=":", alpha=0.85)
    ax.text(x + 0.3, ax.get_ylim()[1], label, color=color, fontsize=6, va="top")


def _draw_ob(ax, ob: dict | None, n: int):
    if ob is None:
        return
    top    = ob.get("top")
    bottom = ob.get("bottom")
    if top is None or bottom is None:
        return
    rect = patches.Rectangle(
        (0, bottom), n, top - bottom,
        facecolor=_OB_CLR, edgecolor=_OB_CLR, alpha=0.18, linewidth=0.8,
    )
    ax.add_patch(rect)
    ax.text(0.5, (top + bottom) / 2, "OB", color=_OB_CLR, fontsize=6, va="center")


def _draw_eql(ax, eql: dict | None):
    if eql is None:
        return
    price = eql.get("price")
    if price is None:
        return
    ax.axhline(price, color=_EQL_CLR, linewidth=0.8, linestyle="-.", alpha=0.85)
    ax.text(0.5, price, " EQL", color=_EQL_CLR, fontsize=6, va="bottom")


def _price_panel(ax, df_w: pd.DataFrame, event_x: int, event_color: str,
                 event_label: str, entry_price: float | None,
                 tp_price: float | None, sl_price: float | None,
                 ob: dict | None, eql: dict | None):
    _plot_candles(ax, df_w)
    _plot_bb50(ax, df_w)
    n = len(df_w)

    if ob:
        _draw_ob(ax, ob, n)
    if eql:
        _draw_eql(ax, eql)
    if entry_price:
        _hline(ax, entry_price, _ENTRY_CLR, "ENTRY", n)
    if tp_price:
        _hline(ax, tp_price, _TP_CLR, "TP", n)
    if sl_price:
        _hline(ax, sl_price, _SL_CLR, "SL", n)

    _event_vline(ax, event_x, event_color, event_label)

    ticks = list(range(0, n, max(1, n // 6)))
    labels = [df_w.iloc[i]["date"] if isinstance(df_w.iloc[i]["date"], str)
              else str(df_w.iloc[i]["date"])[:10] for i in ticks]
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels, rotation=25, ha="right", fontsize=6)
    ax.set_xlim(-1, n)


def _metadata_panel(ax, trade: dict):
    ax.axis("off")
    signal  = trade.get("signal", {})
    setup   = signal.get("setup", {})
    fill    = trade.get("fill") or {}
    result  = trade.get("result") or {}
    events  = trade.get("events", [])

    ob      = setup.get("order_block") or {}
    eql_lvl = setup.get("equal_level") or {}
    div     = setup.get("stoch_divergence", {})

    fill_p  = fill.get("fill_price")
    exit_p  = result.get("exit_price")
    outcome = result.get("outcome", "—")
    pnl_str = ""
    if fill_p and exit_p:
        side = trade.get("side", "BUY")
        raw  = (exit_p - fill_p) / fill_p * 100 if side == "BUY" else (fill_p - exit_p) / fill_p * 100
        pnl_str = f"{raw:+.2f}%"

    # ── Left column ────────────────────────────────────
    left = [
        f"TRADE ID : {trade.get('trade_id', '—')}",
        f"Side      : {trade.get('side', '—')}",
        f"Status    : {trade.get('status', '—')}",
        f"Score     : {signal.get('score', '—')}",
        "",
        "── SETUP ──",
        f"OB top    : {ob.get('top', '—')}",
        f"OB bottom : {ob.get('bottom', '—')}",
        f"OB dir    : {ob.get('direction', '—')}",
        f"EQL price : {eql_lvl.get('price', '—')}",
        f"Stoch div : {div.get('type', '—') if div.get('active') else 'No'}",
        f"Oversold  : {setup.get('stoch_oversold', '—')}",
        f"BB50 entry: {setup.get('bb50_entry', '—')}",
        f"EMA (BB50): {setup.get('ema_value', '—')}",
        "",
        "── EXECUTION ──",
        f"Limit px  : {trade.get('entry', {}).get('limit_price', '—')}",
        f"Fill px   : {fill_p or '—'}",
        f"TP px     : {fill.get('tp_price', '—')}",
        f"SL px     : {fill.get('sl_price', '—')}",
        f"Exit px   : {exit_p or '—'}",
        f"Outcome   : {outcome}",
        f"PnL       : {pnl_str or '—'}",
    ]

    # ── Right column: event pipeline ───────────────────
    right = ["── EVENT PIPELINE ──", ""]
    for ev in events:
        etype = ev.get("event_type", "")
        edt   = ev.get("datetime", "")
        data  = ev.get("data", {})
        price_hint = ""
        if "fill_price" in data:
            price_hint = f"  @ {data['fill_price']}"
        elif "limit_price" in data:
            price_hint = f"  @ {data['limit_price']}"
        elif "exit_price" in data:
            price_hint = f"  @ {data['exit_price']}"
        elif "tp_new" in data:
            price_hint = f"  TP→{data['tp_new']}  SL→{data.get('sl_new','')}"
        right.append(f"{edt}")
        right.append(f"  {etype}{price_hint}")
        right.append("")

    col_x = [0.02, 0.52]
    for col_idx, lines in enumerate([left, right]):
        text = "\n".join(str(l) for l in lines)
        ax.text(col_x[col_idx], 0.97, text,
                transform=ax.transAxes,
                color=_TEXT, fontsize=7.5, family="monospace",
                va="top", ha="left",
                bbox=dict(facecolor=_GRID, edgecolor=_GRID, boxstyle="round,pad=0.4"))


def plot_trade(
    trade: dict,
    df_4h: pd.DataFrame,
    window: int = 60,
    save_to: str | None = None,
):
    signal  = trade.get("signal", {})
    fill    = trade.get("fill") or {}
    result  = trade.get("result") or {}
    setup   = signal.get("setup", {})

    signal_dt = signal.get("datetime")
    fill_dt   = fill.get("datetime")
    exit_dt   = result.get("datetime")

    entry_price = trade.get("entry", {}).get("limit_price")
    fill_price  = fill.get("fill_price")
    tp_price    = fill.get("tp_price")
    sl_price    = fill.get("sl_price")
    exit_price  = result.get("exit_price")
    ob          = setup.get("order_block")
    eql         = setup.get("equal_level")

    # Pre-computar indicadores sobre el histórico completo para que las ventanas
    # reciban valores correctos sin NaN por warm-up insuficiente
    df_4h = df_4h.copy()
    bb_u, bb_m, bb_l = bb50(df_4h["close"])
    df_4h["bb_upper"] = bb_u
    df_4h["bb_mid"]   = bb_m
    df_4h["bb_lower"] = bb_l
    stoch_full = stochastic_oscillator(df_4h)
    df_4h["slow_k"] = stoch_full["slow_k"]
    df_4h["fast_d"] = stoch_full["fast_d"]

    fig = plt.figure(figsize=(26, 18), facecolor=_BG)
    fig.suptitle(
        f"Trade {trade.get('trade_id')}  |  {trade.get('side')}  |  {trade.get('status')}",
        color=_TEXT, fontsize=13, y=0.99,
    )

    gs = gridspec.GridSpec(3, 3, figure=fig,
                           height_ratios=[4, 1, 2],
                           hspace=0.45, wspace=0.25)

    ax_ps = fig.add_subplot(gs[0, 0])
    ax_pf = fig.add_subplot(gs[0, 1])
    ax_pe = fig.add_subplot(gs[0, 2])
    ax_ss = fig.add_subplot(gs[1, 0])
    ax_sf = fig.add_subplot(gs[1, 1])
    ax_se = fig.add_subplot(gs[1, 2])
    ax_md = fig.add_subplot(gs[2, :])

    for ax in (ax_ps, ax_pf, ax_pe, ax_ss, ax_sf, ax_se, ax_md):
        _style_ax(ax)

    # ── Signal window ────────────────────────────────
    if signal_dt:
        df_s, ex_s = _find_window(df_4h, signal_dt, window)
        _style_ax(ax_ps, "① Signal (Entry Placed)")
        _price_panel(ax_ps, df_s, ex_s, _EVENT_CLR["signal"], "SIG",
                     entry_price, tp_price, sl_price, ob, eql)
        _style_ax(ax_ss)
        _plot_stoch(ax_ss, df_s)
    else:
        ax_ps.text(0.5, 0.5, "No signal data", color=_TEXT,
                   ha="center", va="center", transform=ax_ps.transAxes)

    # ── Fill window ──────────────────────────────────
    if fill_dt:
        df_f, ex_f = _find_window(df_4h, fill_dt, window)
        _style_ax(ax_pf, "② Fill (Entry Activated)")
        _price_panel(ax_pf, df_f, ex_f, _EVENT_CLR["fill"], "FILL",
                     fill_price, tp_price, sl_price, ob, eql)
        _style_ax(ax_sf)
        _plot_stoch(ax_sf, df_f)
    else:
        ax_pf.text(0.5, 0.5, "No fill data", color=_TEXT,
                   ha="center", va="center", transform=ax_pf.transAxes)

    # ── Exit window ──────────────────────────────────
    if exit_dt:
        df_e, ex_e = _find_window(df_4h, exit_dt, window)
        outcome = result.get("outcome", "EXIT")
        clr = _TP_CLR if outcome == "TP" else _SL_CLR
        _style_ax(ax_pe, f"③ {outcome} Executed")
        _price_panel(ax_pe, df_e, ex_e, clr, outcome,
                     fill_price, tp_price, sl_price, ob, eql)
        if exit_price:
            _hline(ax_pe, exit_price, clr, "EXIT", len(df_e))
        _style_ax(ax_se)
        _plot_stoch(ax_se, df_e)
    else:
        ax_pe.text(0.5, 0.5, "No exit data (trade open)", color=_TEXT,
                   ha="center", va="center", transform=ax_pe.transAxes)

    # ── Metadata ─────────────────────────────────────
    _metadata_panel(ax_md, trade)

    if save_to:
        plt.savefig(save_to, dpi=150, bbox_inches="tight", facecolor=_BG)
        print(f"Saved → {save_to}")
    else:
        plt.show()
