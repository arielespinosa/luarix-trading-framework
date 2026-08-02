from __future__ import annotations

from datetime import datetime
from typing import List

import pandas as pd
from app.brokers.base import Broker
from app.core.models.market import Candle, Fractal
from config import settings

from app.core.models.orders import OrderRequest
from app.core.models.signals import Side
from app.tradingview.bbands import bb50
from app.tradingview.types import OrderBlock, Pivot, SwingType
from config.settings import ATR_FACTOR
from app.contexts import Entry, StrategyContext


stop_loss_percent = settings.STOP_LOSS_PERCENT
stop_limit_percent = settings.STOP_LIMIT_PERCENT


def calc_quantity(price: float, capital: float, percent: float):
    if not 0 < percent < 1:
        raise ValueError("Percent must be between (0, 1)")
    raw = (capital * percent) / price
    if price >= 10000:
        return round(raw, 4)
    elif price >= 1000:
        return round(raw, 3)
    return round(raw, 2)


def tick_broke_fractal(tick: Candle, fractal: Fractal) -> bool:
    return tick.high > fractal.high or tick.low < fractal.low


def get_swings(df: pd.DataFrame, window=2):
    highs = df["high"].values
    lows = df["low"].values
    pivots: List[Pivot] = []

    for i in range(window, len(df) - window):
        window_highs = highs[i - window : i + window + 1]
        window_lows = lows[i - window : i + window + 1]

        # Pivot High
        if highs[i] == max(window_highs):
            # evita duplicados si hay doble máximo plano
            if list(window_highs).count(highs[i]) == 1:
                pivots.append(Pivot(bar_index=i, swing_type=SwingType.HH))

        # Pivot Low
        if lows[i] == min(window_lows):
            if list(window_lows).count(lows[i]) == 1:
                pivots.append(Pivot(bar_index=i, swing_type=SwingType.LL))

    return pivots


def create_entries(broker: Broker, context: StrategyContext, symbol: str, side: Side, order_block: OrderBlock, capital=1000, score: int | None = None):
    start = datetime.now()
    is_buy = side == Side.BUY

    # BUY:  E1=top (agresivo), E2=mid, E3=bottom (conservador)
    # SELL: E1=bottom (agresivo), E2=mid, E3=top (conservador)
    e1_price = order_block.top if is_buy else order_block.bottom
    mid_price = (order_block.top + order_block.bottom) / 2
    e3_price = order_block.bottom if is_buy else order_block.top

    def _make_entry(price, qty_pct):
        quantity = calc_quantity(price, capital, qty_pct)
        entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
        entry_ack, fills = broker.place_order(entry)
        return Entry(symbol=symbol, side=side, price=price, quantity=quantity,
                     start=start, ack=entry_ack, fills=fills, score=score,
                     client_order_id=entry.client_order_id,
                     exchange_order_id=entry_ack.exchange_order_id)

    context.entry_first_30 = _make_entry(e1_price, 0.3)
    # context.entry_40 = _make_entry(mid_price, 0.4)
    # context.entry_last_30 = _make_entry(e3_price, 0.3)

    print(f"  >> ENTRIES PLACED side={side.value} score={score} "
          f"e1={e1_price:.2f} mid={mid_price:.2f} e3={e3_price:.2f}")


def calc_take_proffit(entry:Entry, candle_df: pd.DataFrame) -> float:
    """ swings = get_swings(candle_df)

    # Obtener ultimo alto
    last_high = candle_df.iloc[-1]["high"] * 1.1  #10% por encima de fallback
    for pivot in swings[-1:]:
        if pivot.swing_type == SwingType.HH or pivot.swing_type == SwingType.HL:
            last_high = candle_df.iloc[pivot.bar_index]["high"]
            break
    """
    is_buy = entry.side == Side.BUY
    tp_in_percent = entry.price * (1 + settings.TAKE_PROFFIT_PERCENT) if is_buy else entry.price * (1 - settings.TAKE_PROFFIT_PERCENT)
    # Obtener ultimo valor del bajo del BB50 Medio
    _, bb50_middle, _ = bb50(candle_df["close"])
    last_bb50 = bb50_middle.iloc[-1] if bb50_middle is not None else -1
    if last_bb50 < 0:
        return tp_in_percent
    return min(tp_in_percent, last_bb50)


def calc_stop_loss(context: StrategyContext, entry: Entry) -> tuple[float, float]:
    if entry:
        # SL es un % por debajo del precio
        is_buy = entry.side == Side.BUY
        stop_price = entry.price - (entry.price * stop_loss_percent) if is_buy else entry.price + (entry.price * stop_loss_percent)
        stop_limit_price = entry.price - (entry.price * stop_limit_percent) if is_buy else entry.price + (entry.price * stop_limit_percent)
    else:
        # Fórmula conceptual: SL = estructura + (ATR × factor). Quien es estructura?
        structure = 10 # Hadrcode por ahora, esto es lo que realmente se propone en la estrategia
        stop_price = structure + (context.atr * ATR_FACTOR)
        stop_limit_price = stop_price * 1.01
    return stop_price, stop_limit_price
