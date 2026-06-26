from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, List

import pandas as pd
import pandas_ta_classic as ta
from app.core.models.market import Candle, Fractal

if TYPE_CHECKING:
    from app.brokers.base import Broker
from app.core.models.orders import OrderRequest
from app.core.models.signals import Side
from app.tradingview.bbands import bb50
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.stochastic_oscillator import stochastic_oscillator
from app.tradingview.types import EqualLevel, OrderBlock, Pivot, SMCConfig, StructureType, SwingType, Trend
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
    context.last_daily_candle_datetime = df.iloc[-1]["date"]
    context.equal_highs = result.equal_highs
    context.equal_lows = result.equal_lows
    context.bos = [structure for structure in result.structure_events if structure.structure is StructureType.BOS]
    context.choch = [structure for structure in result.structure_events if structure.structure is StructureType.CHOCH]
    context.order_blocks = result.internal_order_blocks + result.swing_order_blocks
    context.trend_zones = result.trends


def create_entries(broker: Broker, context: StrategyContext, symbol: str, side: Side, price:float, quantity:float, capital=1000, price_space_percent=0.1):
    start = datetime.now()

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


def calc_take_proffit(candle_df: pd.DataFrame) -> float:
    swings = get_swings(candle_df)

    # Obtener ultimo alto
    last_high = candle_df.iloc[-1]["high"] * 1.1  #10% por encima de fallback
    for pivot in swings[-1:]:
        if pivot.swing_type == SwingType.HH or pivot.swing_type == SwingType.HL:
            last_high = candle_df.iloc[pivot.bar_index]["high"]
            break

    # Obtener ultimo valor del bajo del BB50
    _, _, bb50_lower = bb50(candle_df["close"])
    last_bb50 = bb50_lower.iloc[-1] if bb50_lower is not None else -1
    if last_bb50 < 0:
        return last_high
    return last_high if last_high < last_bb50 else last_bb50


def calc_stop_loss(context: StrategyContext) -> float:
    # Fórmula conceptual: SL = estructura + (ATR × factor). Quien es estructura?
    # Supongo que sea la liquidez más próxima
    structure = 10
    return structure + (context.atr * ATR_FACTOR) 


def exist_equals(tick: Candle, context: StrategyContext) -> EqualLevel | None:
    if context.trend == Trend.BEARISH:
        for eql in context.equal_lows:
            if eql.price > tick.low:
                return eql
        return None
    if context.trend == Trend.BULLISH:
        for eqh in context.equal_highs:
            if eqh.price < tick.high:
                return eqh
        return None


def exist_orderblock(tick: Candle, context: StrategyContext) -> OrderBlock | None:
    equal = exist_equals(tick, context)
    if not equal:
        return None
    for ob in context.order_blocks:
        if ob.mitigated:
            continue
        if context.trend == Trend.BEARISH and equal.price > ob.top:
            return ob
        if context.trend == Trend.BULLISH and equal.price < ob.bottom:
            return ob
    return None


def is_stochastic_oscillator_in_over_sell(df: pd.DataFrame) -> bool:
    if len(df) < 20:
        return False
    stoch = stochastic_oscillator(df)
    last_k = stoch["slow_k"].dropna()
    return len(last_k) > 0 and last_k.iloc[-1] < 20


def is_stochastic_oscillator_in_over_buy(df: pd.DataFrame) -> bool:
    if len(df) < 20:
        return False
    stoch = stochastic_oscillator(df)
    last_k = stoch["slow_k"].dropna()
    return len(last_k) > 0 and last_k.iloc[-1] > 80


def stochastic_oscillator_have_divergence(df: pd.DataFrame) -> bool:
    if len(df) < 20:
        return False
    stoch = stochastic_oscillator(df)
    k = stoch["slow_k"].dropna()
    close = df["close"].iloc[-len(k):]

    if len(k) < 20:
        return False

    mid = len(k) // 2

    close_low_first = close.iloc[:mid].min()
    close_low_second = close.iloc[mid:].min()
    k_low_first = k.iloc[:mid].min()
    k_low_second = k.iloc[mid:].min()

    close_high_first = close.iloc[:mid].max()
    close_high_second = close.iloc[mid:].max()
    k_high_first = k.iloc[:mid].max()
    k_high_second = k.iloc[mid:].max()

    if close_low_second < close_low_first and k_low_second > k_low_first:
        return True

    if close_high_second > close_high_first and k_high_second < k_high_first:
        return True

    return False


def bb50_entry_exist(tick: Candle, df: pd.DataFrame, context: StrategyContext) -> bool:
    if len(df) < 50:
        return False
    bb_u, _, bb_l = bb50(df["close"])
    if bb_l is None or bb_l.empty:
        return False
    close = tick.close
    if context.trend == Trend.BULLISH:
        return close <= bb_l.iloc[-1]
    elif context.trend == Trend.BEARISH:
        return close >= bb_u.iloc[-1]
    return False


def calc_strategy_score(tick: Candle, df: pd.DataFrame, context: StrategyContext) -> int:
    score = 0
    equal = exist_equals(tick, context)
    order_block = exist_orderblock(tick, context)
    
    if equal:
        score += 30

    if order_block:
        score += 20

    if stochastic_oscillator_have_divergence(df):
        score += 15

    if is_stochastic_oscillator_in_over_buy(df):
        score += 5

    if bb50_entry_exist(tick, df, context):
        score += 10

    return score