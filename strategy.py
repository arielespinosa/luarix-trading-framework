from datetime import datetime
from typing import TYPE_CHECKING, List

import pandas as pd
import pandas_ta_classic as ta
from app.core.models.market import Candle, Fractal
from config import settings

if TYPE_CHECKING:
    from app.brokers.base import Broker
from app.core.models.orders import OrderRequest
from app.core.models.signals import Side
from app.tradingview.bbands import bb50
from app.tradingview.smc_indicator import SMCIndicator
from app.tradingview.stochastic_oscillator import stochastic_oscillator
from app.tradingview.types import Direction, EqualLevel, OrderBlock, Pivot, SMCConfig, StructureType, SwingType, Trend
from config.settings import ATR_FACTOR
from models import Entry, StrategyContext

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


def get_trend(df: pd.DataFrame):
    return Trend.BULLISH 


def initialize_ipda_target_elements(context: StrategyContext):
    df = context.daily_candle_df
    atr_precomputed = ta.atr(df["high"], df["low"], df["close"], 100)
    ohlcv_df = df.reset_index(drop=True)
    config = SMCConfig(swing_length=50, detect_fvg=True)
    result = SMCIndicator(config).run(ohlcv_df, precomputed_atr=atr_precomputed)

    context.atr = atr_precomputed.iloc[-1]
    context.last_daily_candle_datetime = df.iloc[-1]["date"]
    if context.last_daily_candle_datetime.tzinfo is None:
        context.last_daily_candle_datetime = context.last_daily_candle_datetime.tz_localize("UTC")
    
    context.equal_highs = result.equal_highs
    context.equal_lows = result.equal_lows
    context.bos = [structure for structure in result.structure_events if structure.structure is StructureType.BOS]
    context.choch = [structure for structure in result.structure_events if structure.structure is StructureType.CHOCH]
    context.order_blocks = result.internal_order_blocks + result.swing_order_blocks
    context.trend_zones = result.trends
    context.side = Side.BUY if context.trend == Trend.BULLISH else Side.SELL
    context.fair_value_gaps = result.fair_value_gaps

    # Niveles anuales y semestrales calculados por fecha de calendario
    current_dt = context.last_daily_candle_datetime

    year_start = pd.Timestamp(current_dt.year, 1, 1, tz="UTC")
    annual = ohlcv_df[ohlcv_df["date"] >= year_start]
    if not annual.empty:
        context.annual_high       = float(annual["high"].max())
        context.annual_low        = float(annual["low"].min())
        context.annual_high_index = int(annual["high"].idxmax())
        context.annual_low_index  = int(annual["low"].idxmin())

        context.semester_high       = context.annual_high
        context.semester_low        = context.annual_low
        context.semester_high_index = context.annual_high_index
        context.semester_low_index  = context.annual_low_index


def create_entries(broker: Broker, context: StrategyContext, symbol: str, side: Side, order_block: OrderBlock, capital=1000):
    start = datetime.now()
    is_buy = side == Side.BUY

    # BUY:  E1=top (agresivo), E2=mid, E3=bottom (conservador)
    # SELL: E1=bottom (agresivo), E2=mid, E3=top (conservador)
    e1_price = order_block.top if is_buy else order_block.bottom # Alto o bajo del Order Block según la dirección de la operación
    mid_price = (order_block.top + order_block.bottom) / 2       # Middle del Order Block
    e3_price = order_block.bottom if is_buy else order_block.top # Alto o bajo del Order Block según la dirección de la operación

    # Primera entrada del 30% del capital
    price = e1_price
    quantity = calc_quantity(price, capital, 0.3)
    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
    entry_ack, fills = broker.place_order(entry)
    entry_first_30 = Entry(symbol=symbol, side=side, price=price, quantity=quantity, start=start, ack=entry_ack, fills=fills, client_order_id=entry.client_order_id, exchange_order_id=entry_ack.exchange_order_id)
    context.entry_first_30 = entry_first_30

    """ 
    # Segunda entrada del 40% del capital — midpoint del Order Block
    price = mid_price
    quantity = calc_quantity(price, capital, 0.4)
    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
    entry_ack, fills = broker.place_order(entry)
    entry_40 = Entry(symbol=symbol, side=side, price=price, quantity=quantity, start=start, ack=entry_ack, fills=fills, client_order_id=entry.client_order_id, exchange_order_id=entry_ack.exchange_order_id)
    context.entry_40 = entry_40

    # Tercera entrada del 30% del capital
    price = e3_price
    quantity = calc_quantity(price, capital, 0.3)
    entry = OrderRequest(symbol=symbol, side=side, quantity=quantity, price=price)
    entry_ack, fills = broker.place_order(entry)
    entry_last_30 = Entry(symbol=symbol, side=side, price=price, quantity=quantity, start=start, ack=entry_ack, fills=fills, client_order_id=entry.client_order_id, exchange_order_id=entry_ack.exchange_order_id)    
    context.entry_last_30 = entry_last_30 
    """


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


def exist_equals(tick: Candle, context: StrategyContext) -> EqualLevel | None:
    """
    Verifica si el tick actual ha barrido la liquidez de los Equal Lows
    sin romper la estructura a la baja (Evitar Falsos Quiebres).
    """
    if context.trend == Trend.BULLISH:
        # LONG: bajos iguales (equal lows) como zona de liquidez debajo del precio
        for eql in context.equal_lows:
            if tick.low < eql.price:   # el precio barrió por debajo del bajo igual
                # FILTRO CRÍTICO: ¿Es un Quiebre Estructural o una Barrida?
                # Si el precio de CIERRE está por debajo del nivel, NO es barrida, es continuación bajista.
                if tick.close <= eql.price:
                    # El cuerpo de la vela cerró abajo -> Falso Quiebre / BOS inminente
                    return None 
                
                # Condición 2: Si el mínimo perforó pero el cierre recuperó el nivel,
                # significa que dejó una mecha por debajo. ¡Esto es un SWEEP válido!
                if tick.close > eql.price:
                    return eql
        return None
    if context.trend == Trend.BEARISH:
        # SHORT: altos iguales (equal highs) como zona de liquidez encima del precio
        for eqh in context.equal_highs:
            if tick.high > eqh.price:  # el precio barrió por encima del alto igual
                # FILTRO: si el cierre está por encima del nivel, NO es barrida
                if tick.close >= eqh.price:
                    return None
                return eqh
        return None


def exist_orderblock(tick: Candle, context: StrategyContext) -> OrderBlock | None:
    equal = exist_equals(tick, context)
    if not equal:
        return None
    is_buy = context.trend == Trend.BULLISH
    best = None
    for ob in context.order_blocks:
        if ob.mitigated:
            continue
        # BUY:  OB below EQL → pick the one closest to equal.price (highest top)
        if is_buy and ob.top < equal.price:
            if best is None or ob.top > best.top:
                best = ob
        # SELL: OB above EQH → pick the one closest to equal.price (lowest bottom)
        if not is_buy and ob.bottom > equal.price:
            if best is None or ob.bottom < best.bottom:
                best = ob
    return best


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


def stochastic_oscillator_have_divergence(df: pd.DataFrame) -> Trend | None:
    if len(df) < 20:
        return None
    
    stoch = stochastic_oscillator(df)
    k = stoch["slow_k"].dropna()
    close = df["close"].iloc[-len(k):]

    if len(k) < 20:
        return None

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
        return Trend.BULLISH

    if close_high_second > close_high_first and k_high_second < k_high_first:
        return Trend.BEARISH

    return None


def exist_bullish_fvg(tick: Candle, context: StrategyContext) -> bool:
    for fvg in context.fair_value_gaps:
        if fvg.direction == 1 and fvg.bottom <= tick.close <= fvg.top:
            return True
    return False


def bb50_entry_exist(tick: Candle, df: pd.DataFrame, context: StrategyContext) -> bool:
    if len(df) < 50:
        return False
    bb_u, _, bb_l = bb50(df["close"])
    if bb_l is None or bb_l.empty or bb_u is None or bb_u.empty:
        return False
    close = tick.close
    if context.side == Side.BUY:
        return close <= bb_l.iloc[-1]
    elif context.side == Side.SELL:
        return close >= bb_u.iloc[-1]
    return False


def calc_strategy_score(tick: Candle, df: pd.DataFrame, context: StrategyContext) -> tuple[int, dict]:
    # 1. Extraemos la confluencia de barrida de liquidez primero (Mínimos Iguales / Equal Lows)
    equal = exist_equals(tick, context)

    # ---- REGLA CRÍTICA IPDA (Sección 5 y 7 del PDF) ----
    # BEARISH sin barrida de liquidez → no operar (la tendencia va en contra de LONG)
    if context.trend == Trend.BEARISH and not equal:
        structure = {
            "equal": None, "order_block": None, "divergence": False,
            "stochastic_in_over_sell": False, "stochastic_in_over_buy": False,
            "bb50_entry": False, "side": context.side,
        }
        return 0, structure

    score = 0
    order_block = exist_orderblock(tick, context)
    divergence = stochastic_oscillator_have_divergence(df)
    is_buy = context.side == Side.BUY

    structure = {
        "equal": equal,
        "order_block": order_block,
        "divergence": divergence,
        "stochastic_in_over_sell": False,
        "stochastic_in_over_buy": False,
        "bb50_entry": False,
        "side": context.side,
    }

    if equal:
        score += 35

    if order_block:
        score += 25

    if divergence:
        score += 20

    # LONG → stochastic oversold (sobreventa)
    # SHORT → stochastic overbought (sobrecompra)
    if is_buy:
        if is_stochastic_oscillator_in_over_sell(df):
            structure["stochastic_in_over_sell"] = True
            score += 15
        if bb50_entry_exist(tick, df, context):
            structure["bb50_entry"] = True
            score += 15
    else:
        if is_stochastic_oscillator_in_over_buy(df):
            structure["stochastic_in_over_buy"] = True
            score += 15
        # SHORT: precio cerca de banda superior BB
        bb_u, _, _ = bb50(df["close"])
        if bb_u is not None and not bb_u.empty and tick.close >= bb_u.iloc[-1]:
            structure["bb50_entry"] = True
            score += 15

    # ---- BONUS POR TENDENCIA ----
    # LONG en BULLISH o SHORT en BEARISH reciben bonus direccional
    if (is_buy and context.trend == Trend.BULLISH) or (not is_buy and context.trend == Trend.BEARISH):
        score += 10

    return score, structure
