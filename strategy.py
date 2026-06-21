from dataclasses import dataclass
from enum import Enum, auto
from app.core.models.market import Candle
from app.tradingview.constants import BOS
from app.tradingview.types import OrderBlock, Trend


contador = 0

class StrategyPhase(Enum):
    WAIT_TREND = auto()
    WAIT_BOS = auto()
    WAIT_PULLBACK = auto()
    WAIT_OB = auto()
    WAIT_CONFIRMATION = auto()
    READY_TO_ENTER = auto()
    IN_POSITION = auto()
    COMPLETED = auto()


@dataclass
class StrategyContext:

    phase: StrategyPhase = StrategyPhase.WAIT_TREND

    trend: Trend | None = None

    bos: BOS | None = None

    choch: CHoCH | None = None

    pullback: Pullback | None = None

    order_block: OrderBlock | None = None

    fvg: FVG | None = None

    entry: EntrySetup | None = None

    position: Position | None = None




def tick_broke_fractal(tick: Candle):
    global contador
    contador += 1
    return contador == 5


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

def calc_strategy_score(tick: Candle):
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