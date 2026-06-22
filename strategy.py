from typing import List

import pandas as pd
import pandas_ta_classic as ta
from app.core.models.market import Candle
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.types import OrderBlock, Pivot, SMCConfig, StructureType, SwingType, Trend
from models import StrategyContext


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



def exist_equals():
    return True

def exist_orderblock():
    return True

def is_stochastic_oscillator_in_over_sell():
    return True

def is_stochastic_oscillator_in_over_buy():
    return True

def stochastic_oscillator_have_divergence():
    return True

def bb50_entry_exist():
    return True


def calc_strategy_score(tick: Candle, context: StrategyContext):
    score = 0
    if exist_equals():
        score += 30

    if exist_orderblock():
        score += 20

    if stochastic_oscillator_have_divergence():
        score += 15

    if is_stochastic_oscillator_in_over_buy():
        score += 5

    if bb50_entry_exist():
        score += 10

    return score