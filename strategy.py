from datetime import datetime
from typing import List

import pandas as pd
import pandas_ta_classic as ta
from app.brokers.base import Broker
from app.core.models.market import Candle
from app.core.models.orders import OrderRequest
from app.core.models.signals import Side
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.types import OrderBlock, Pivot, SMCConfig, StructureType, SwingType, Trend
from models import Entry, StrategyContext


contador = 0


def tick_broke_fractal(tick: Candle):
    global contador
    contador += 1
    return contador == 5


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
                pivots.append(Pivot(bar_index=i, swing_type=SwingType.HH))

    return pivots


def initialize_ipda_target_elements(df: pd.DataFrame, context: StrategyContext):
    atr_precomputed = ta.atr(df["high"], df["low"], df["close"], 100)
    ohlcv_df = df.reset_index(drop=True)
    config = SMCConfig(swing_length=50)
    result = SMCIndicator(config).run(ohlcv_df, precomputed_atr=atr_precomputed)

    context.equal_highs = result.equal_highs
    context.equal_lows = result.equal_lows
    context.bos = [structure for structure in result.structure_events if structure.structure is StructureType.BOS]
    context.choch = [structure for structure in result.structure_events if structure.structure is StructureType.CHOCH]
    context.order_blocks = result.internal_order_blocks + result.swing_order_blocks
    context.trend_zones = result.trends


def create_entries(broker: Broker, context: StrategyContext, symbol: str, side: Side, quantity:float, price_space_percent=0.1):
    start = datetime.now()

    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity)
    entry_ack, fills = broker.place_order(entry)
    entry_first_30 = Entry(start=start, ack=entry_ack, fills=fills)

    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity * (1 + price_space_percent))
    entry_ack, fills = broker.place_order(entry)
    entry_40 = Entry(start=start, ack=entry_ack, fills=fills)

    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity * (1 + price_space_percent * 2))
    entry_ack, fills = broker.place_order(entry)
    entry_last_30 = Entry(start=start, ack=entry_ack, fills=fills)

    context.entry_first_30 = entry_first_30
    context.entry_40 = entry_40
    context.entry_last_30 = entry_last_30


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