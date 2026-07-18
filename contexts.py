from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, List
import numpy as np
import pandas as pd
import pandas_ta_classic as ta
import pandas_luarix  # noqa: F401 (import registers .smc accessor)

if TYPE_CHECKING:
    from app.brokers.base import Broker

from app.core.models.market import Fractal
from app.core.models.orders import Fill, OrderAck
from app.core.models.signals import Side
from app.tradingview.types import (Direction, EqualLevel, FairValueGap, OrderBlock, Pivot,  StructureEvent,
    StructureType, Trend, TrendZone,
)


class EntryStatus(Enum):
    NEW = "NEW"
    FILLED = "FILLED"
    STOP_lOSS_BROKEN = "STOP_lOSS_BROKEN"
    TAKED = "TAKED"


@dataclass
class Entry:
    symbol: str
    side: Side
    price: float
    quantity: float
    start: datetime
    end: datetime | None = None
    ack: OrderAck | None = None
    fills: List[Fill] = field(default_factory=list)
    status: EntryStatus = EntryStatus.NEW
    score: int | None = None

    # --- Identificadores ---
    client_order_id: str | None = None
    exchange_order_id: str | None = None

    # --- TP/SL dinámicos ---
    tp_price: float | None = None
    sl_price: float | None = None
    tp_ack: OrderAck | None = None
    sl_ack: OrderAck | None = None

    # --- OCO asociado ---
    oco_list_id: int | None = None
    oco_tp_order_id: int | None = None
    oco_sl_order_id: int | None = None

    # --- Métodos útiles ---
    def add_fill(self, fill: Fill):
        self.fills.append(fill)

    def update_tp(self, new_tp: float):
        self.tp_price = new_tp

    def update_sl(self, new_sl: float):
        self.sl_price = new_sl

    def is_open(self) -> bool:
        return self.status == EntryStatus.NEW


@dataclass
class StrategyContext:
    symbol: str
    capital: float
    start: datetime
    fractal: Fractal | None = None
    side: Side = Side.BUY
    atr: float | None = None
    last_daily_candle_datetime: datetime | None = None
    daily_candle_df: pd.DataFrame | None = None
    hourly_4_candle_df: pd.DataFrame | None = None
    
    annual_high: float | None = None
    annual_low: float | None = None
    annual_high_index: int | None = None
    annual_low_index: int | None = None
    semester_high: float | None = None
    semester_low: float | None = None
    semester_high_index: int | None = None
    semester_low_index: int | None = None

    bos: List[StructureEvent] = field(default_factory=list)    
    choch: List[StructureEvent] = field(default_factory=list)
    order_blocks: List[OrderBlock] = field(default_factory=list)

    fair_value_gaps: List[FairValueGap] = field(default_factory=list)
    equal_highs: List[EqualLevel] = field(default_factory=list)
    equal_lows: List[EqualLevel] = field(default_factory=list)

    trend_zones: List[TrendZone] = field(default_factory=list)
    primary_highs: list = field(default_factory=list)
    primary_lows: list = field(default_factory=list)

    entry_first_30: Entry | None = None
    entry_40: Entry | None = None
    entry_last_30: Entry | None = None

    @property
    def trend(self) -> Trend:
        raise NotImplementedError("Must implement this property function")
    
    def get_entry(self, exchange_order_id: str) -> Entry | None:
        for entry in self.entries:
            if str(entry.exchange_order_id) == str(exchange_order_id):
                return entry
        return None
    
    def initialize(self):
        raise NotImplementedError()

@dataclass
class IPDAStrategyContext(StrategyContext):
    
    @property
    def trend(self) -> Trend | None:
        return self.fractal.trend
    
    @property
    def amount_of_entries(self):
        total = 0
        if self.entry_first_30:
            total += 1
        if self.entry_40:
            total += 1
        if self.entry_last_30:
            total += 1
        return total
    
    @property
    def amount_waiting_entries(self):
        total = 0
        for entry in self.entries:
            if entry.status == EntryStatus.NEW:
                total += 1
        return total
    
    @property
    def amount_filled_entries(self):
        total = 0
        for entry in self.entries:
            if entry.status == EntryStatus.FILLED:
                total += 1
        return total
    
    @property
    def amount_taked_entries(self):
        total = 0
        for entry in self.entries:
            if entry.status in [EntryStatus.TAKED]:
                total += 1
        return total
    
    @property
    def entries(self) -> List[Entry] | List:
        entries = []
        if self.entry_first_30:
            entries.append(self.entry_first_30)
        if self.entry_40:
            entries.append(self.entry_40)
        if self.entry_last_30:
            entries.append(self.entry_last_30)
        return entries

    def cancel_pending_entries(self, broker: Broker):
        for entry in self.entries:
            if entry.status == EntryStatus.NEW:
                broker.cancel_order(entry.symbol, entry.exchange_order_id)

    def initialize(self):
        fractal_start_date = self.fractal.start_date
        self.update_annual_high_and_low(start=fractal_start_date)
        self.update_semester_high_and_low(start=fractal_start_date)
        self.update_market_structure()

    def reset(self):
        self.last_daily_candle_datetime = None
        self.atr = None
        self.bos.clear()
        self.choch.clear()
        self.order_blocks.clear()
        self.fair_value_gaps.clear()
        self.equal_highs.clear()
        self.equal_lows.clear()
        self.trend_zones.clear()
        self.primary_highs.clear()
        self.primary_lows.clear()
        self.entry_first_30 = None
        self.entry_40 = None
        self.entry_last_30 = None

    def update_annual_high_and_low(self, start: datetime):
        current_year_df = self.daily_candle_df[self.daily_candle_df["date"].dt.year == start.year]
        self.annual_high = max(current_year_df["high"])
        self.annual_low = min(current_year_df["low"])

    def update_semester_high_and_low(self, start: datetime):
        if start.month <= 6:
            current_semester_df = self.daily_candle_df[
                (self.daily_candle_df["date"].dt.year == start.year) & 
                (self.daily_candle_df["date"].dt.month <= 6)
            ]
        else:
            current_semester_df = self.daily_candle_df[
                (self.daily_candle_df["date"].dt.year == start.year) &
                (self.daily_candle_df["date"].dt.month > 6)
            ]
        
        self.semester_high = max(current_semester_df["high"])
        self.semester_low = min(current_semester_df["low"])

    def update_market_structure(self):
        update_daily_structure(self)
        update_4h_orderblocks(self)


def _run_smc(df: pd.DataFrame) -> dict:
    """
    Calcula estructuras SMC via pandas_luarix sobre un DataFrame.
    Devuelve un dict con claves compatibles con los fields del context.
    """
    pdf = df.set_index("date") if "date" in df.columns else df.copy()

    # Equal HL (length=3, ATR_PIVOT — mismo default que SMCConfig)
    eq_highs = pdf.smc.equal_high(length=3, equal_threshold=0.1, include_mitigated=True, as_records=True)
    eq_lows = pdf.smc.equal_low(length=3, equal_threshold=0.1, include_mitigated=True, as_records=True)

    # BOS / CHoCH
    bc = pdf.smc.bos_choch(length=50, as_records=True)

    # Order blocks
    swing_obs = pdf.smc.order_blocks(length=50, as_records=True)
    internal_obs = pdf.smc.order_blocks(length=5, as_records=True)

    # FVGs
    fvgs = pdf.smc.fair_value_gaps(include_filled=True, as_records=True)

    # ATR (para context.atr)
    atr = ta.atr(pdf["high"], pdf["low"], pdf["close"], length=100)

    return {
        "equal_highs": eq_highs,
        "equal_lows": eq_lows,
        "bos": [r for r in bc if r["structure_type"] == "BOS"],
        "choch": [r for r in bc if r["structure_type"] == "CHOCH"],
        "swing_order_blocks": swing_obs,
        "internal_order_blocks": internal_obs,
        "fair_value_gaps": fvgs,
        "atr": float(atr.iloc[-1]) if not atr.empty else 0.0,
    }


def initialize_ipda_target_elements(context: StrategyContext):
    df = context.daily_candle_df
    smc = _run_smc(df)

    context.atr = smc["atr"]
    context.last_daily_candle_datetime = df.iloc[-1]["date"]
    context.equal_highs = [_to_equal_level(r) for r in smc["equal_highs"]]
    context.equal_lows = [_to_equal_level(r) for r in smc["equal_lows"]]
    context.bos = [_to_structure_event(r) for r in smc["bos"]]
    context.choch = [_to_structure_event(r) for r in smc["choch"]]
    context.order_blocks = [_to_order_block(r) for r in smc["swing_order_blocks"] + smc["internal_order_blocks"]]
    context.trend_zones = []
    context.side = Side.BUY if context.trend == Trend.BULLISH else Side.SELL
    context.fair_value_gaps = [_to_fair_value_gap(r) for r in smc["fair_value_gaps"]]


def update_daily_structure(context: StrategyContext):
    """Re-ejecuta SMC en 1d (sin OBs) — llamado cada nuevo daily."""
    df = context.daily_candle_df
    smc = _run_smc(df)

    context.atr = smc["atr"]
    context.equal_highs = [_to_equal_level(r) for r in smc["equal_highs"]]
    context.equal_lows = [_to_equal_level(r) for r in smc["equal_lows"]]
    context.bos = [_to_structure_event(r) for r in smc["bos"]]
    context.choch = [_to_structure_event(r) for r in smc["choch"]]
    context.trend_zones = []
    context.fair_value_gaps = [_to_fair_value_gap(r) for r in smc["fair_value_gaps"]]
    context.side = Side.BUY if context.trend == Trend.BULLISH else Side.SELL
    context.primary_highs.clear()
    context.primary_lows.clear()


def update_4h_orderblocks(context: StrategyContext):
    """Ejecuta SMC en 4h y guarda solo los Order Blocks."""
    df = context.hourly_4_candle_df
    if df is None or df.empty:
        return
    smc = _run_smc(df)
    context.order_blocks = [_to_order_block(r) for r in smc["swing_order_blocks"] + smc["internal_order_blocks"]]


# ------------------------------------------------------------------
# Mini-conversores: record dict -> dataclass del context
# ------------------------------------------------------------------

def _to_equal_level(r: dict) -> EqualLevel:
    return EqualLevel(**r)

def _to_order_block(r: dict) -> OrderBlock:
    return OrderBlock(**r)

def _to_fair_value_gap(r: dict) -> FairValueGap:
    return FairValueGap(**r)

def _to_structure_event(r: dict) -> StructureEvent:
    return StructureEvent(
        structure=StructureType.BOS if r["structure_type"] == "BOS" else StructureType.CHOCH,
        direction=Direction.BULLISH if r["direction"] == 1 else Direction.BEARISH,
        pivot=Pivot(level=r["pivot_level"], bar_index=r["pivot_bar_index"]),
        broken_index=r["broken_bar_index"],
        broken_price=0.0,  # no se usa en condiciones
        broken_time=r["broken_time"],
    )
