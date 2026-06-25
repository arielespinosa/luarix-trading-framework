from __future__ import annotations

from datetime import datetime
from typing import List

import pandas as pd
import pandas_ta_classic as ta
from app.brokers.base import Broker
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderRequest
from app.core.models.signals import Side
from app.tradingview.bbands import bb50
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.types import OrderBlock, Pivot, SMCConfig, StructureType, SwingType, Trend
from config.settings import ATR_FACTOR
from models import Entry, StrategyContext


def calc_quantity(price: float, capital: float, percent: float):
    if not 0 < percent < 1:
        raise ValueError("Percent must be between (0, 1)")
    return round((capital * percent) / price, 2)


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


def get_trend(df: pd.DataFrame):
    return Trend.BULLISH 


def initialize_ipda_target_elements(df: pd.DataFrame, context: StrategyContext):
    atr_precomputed = ta.atr(df["high"], df["low"], df["close"], 100)
    ohlcv_df = df.reset_index(drop=True)
    config = SMCConfig(swing_length=50)
    result = SMCIndicator(config).run(ohlcv_df, precomputed_atr=atr_precomputed)

    context.atr = atr_precomputed.iloc[-1]
    context.equal_highs = result.equal_highs
    context.equal_lows = result.equal_lows
    context.bos = [structure for structure in result.structure_events if structure.structure is StructureType.BOS]
    context.choch = [structure for structure in result.structure_events if structure.structure is StructureType.CHOCH]
    context.order_blocks = result.internal_order_blocks + result.swing_order_blocks
    context.trend_zones = result.trends


def create_entries(broker: Broker, context: StrategyContext, symbol: str, side: Side, price:float, quantity:float, capital=1000, price_space_percent=0.1):
    start = datetime.now()
    price = price

    # Primera entrada del 30% del capital
    quantity = calc_quantity(price, capital, 0.3)
    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
    entry_ack, fills = broker.place_order(entry)
    entry_first_30 = Entry(symbol=symbol, side=side, price=price, quantity=quantity, start=start, ack=entry_ack, fills=fills, client_order_id=entry.client_order_id, exchange_order_id=entry_ack.exchange_order_id)
    context.entry_first_30 = entry_first_30

    # Segunda entrada del 40% del capital
    price -= (price * price_space_percent)
    quantity = calc_quantity(price, capital, 0.4)
    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
    entry_ack, fills = broker.place_order(entry)
    entry_40 = Entry(symbol=symbol, side=side, price=price, quantity=quantity, start=start, ack=entry_ack, fills=fills, client_order_id=entry.client_order_id, exchange_order_id=entry_ack.exchange_order_id)
    context.entry_40 = entry_40

    # Tercera entrada del 30% del capital
    price -= (price * price_space_percent)
    quantity = calc_quantity(price, capital, 0.3)
    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
    entry_ack, fills = broker.place_order(entry)
    entry_last_30 = Entry(symbol=symbol, side=side, price=price, quantity=quantity, start=start, ack=entry_ack, fills=fills, client_order_id=entry.client_order_id, exchange_order_id=entry_ack.exchange_order_id)    
    context.entry_last_30 = entry_last_30


def update_take_proffit(candle_df: pd.DataFrame, entry: Entry):
    # Fallback fijo si no hay suficientes datos
    entry.tp_price = (entry.price * 1.10 if entry.side == Side.BUY
                      else entry.price * 0.90)  # Para caso de short

    swings = get_swings(candle_df)

    # Obtener ultimo alto
    last_high = candle_df.iloc[-1]["high"] * 1.1  #10% por encima de fallback
    for pivot in swings[-1:]:
        if pivot.swing_type == SwingType.HH or pivot.swing_type == SwingType.HL:
            last_high = candle_df.iloc[pivot.bar_index]["high"]
            break

    # Obtener ultimo valor del bajo del BB50
    _, _, bb50_lower = bb50(candle_df["close"])
    last_bb50 = bb50_lower[-1]

    entry.tp_price = last_high if last_high < last_bb50 else last_bb50

def update_stop_loss(context: StrategyContext, entry: Entry):
    if entry.side == Side.BUY:
        entry.sl_price = entry.price - (context.atr * ATR_FACTOR)
    else:
        entry.sl_price = entry.price + (context.atr * ATR_FACTOR) 

def exist_equals(context: StrategyContext):
    return len(context.equal_highs) > 0 or len(context.equal_lows) > 0

def exist_orderblock(context: StrategyContext):
    return len(context.order_blocks) > 0

def is_stochastic_oscillator_in_over_sell():
    return True

def is_stochastic_oscillator_in_over_buy():
    return True

def stochastic_oscillator_have_divergence():
    return True

def bb50_entry_exist(tick: Candle, df: pd.DataFrame, context: StrategyContext) -> bool:
    # bb = ta.bbands(df["close"], length=50, std=2)
    # last = bb.iloc[-1]
    # close = tick.close

    # if context.trend == Trend.BULLISH:
    #     return close <= last["BBL_50_2.0"]
    # elif context.trend == Trend.BEARISH:
    #     return close >= last["BBU_50_2.0"]
    # return False
    return True


def calc_strategy_score(tick: Candle, df: pd.DataFrame, context: StrategyContext) -> int:
    score = 0
    if exist_equals(context):
        score += 30

    if exist_orderblock(context):
        score += 20

    if stochastic_oscillator_have_divergence():
        score += 15

    if is_stochastic_oscillator_in_over_buy():
        score += 5

    if bb50_entry_exist(tick, df, context):
        score += 10

    return score