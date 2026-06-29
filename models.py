from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import TYPE_CHECKING, List
import pandas as pd

if TYPE_CHECKING:
    from app.brokers.base import Broker

from app.core.models.market import Fractal
from app.core.models.orders import Fill, OrderAck
from app.core.models.signals import Side
from app.tradingview.constants import BOS
from app.tradingview.types import Direction, EqualLevel, FairValueGap, OrderBlock, StructureEvent, Trend, TrendZone


class EntryStatus(Enum):
    WAITING = "WAITING"
    FILLED = "FILLED"
    STARTED = "STARTED"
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
    status: EntryStatus = EntryStatus.WAITING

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
        return self.status in (EntryStatus.WAITING, EntryStatus.STARTED, EntryStatus.FILLED)


@dataclass
class StrategyContext:
    start: datetime
    fractal: Fractal | None = None
    side: Side = Side.BUY
    atr: float | None = None
    last_daily_candle_datetime: datetime | None = None
    daily_candle_df: pd.DataFrame | None = None
    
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
    def trend(self) -> Trend | None:
        if self.trend_zones.__len__() == 0:
            return None
        last_trend_zone_direction = self.trend_zones[-1].direction
        if last_trend_zone_direction == Direction.BULLISH:
            return Trend.BULLISH
        elif last_trend_zone_direction == Direction.BEARISH:
            return Trend.BEARISH
    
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
            if entry.status == EntryStatus.WAITING:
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

    def get_entry(self, exchange_order_id: str) -> Entry | None:
        for entry in self.entries:
            if entry.exchange_order_id == exchange_order_id:
                return entry
        return None

    def cancel_pending_entries(self, broker: Broker):
        for entry in self.entries:
            if entry.status == EntryStatus.WAITING:
                broker.cancel_order(entry.symbol, entry.exchange_order_id)

    def reset(self):
        # El contexto macro (annual/semester) se preserva — sigue siendo válido
        # Se limpia la estructura IPDA y las entradas para el próximo ciclo
        # last_daily_candle_datetime = None fuerza un refresco IPDA en el próximo tick 4H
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
        


