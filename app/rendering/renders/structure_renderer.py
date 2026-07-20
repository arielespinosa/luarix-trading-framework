from __future__ import annotations
from datetime import timedelta
from typing import Any
from app.tradingview.types import EqualLevel, OrderBlock, StructureEvent

from dataclasses import dataclass
from lightweight_charts import Chart

from app.rendering.colors import Colors




@dataclass
class RenderObject:
    
    def __init__(self):
        self._created = False

    def render(self, chart: Any):
        raise NotImplementedError

    def delete(self, chart: Any):
        raise NotImplementedError

    def sync(self, chart: Any):
        # patrón recomendado
        if not self._created:
            self.render(chart)
            self._created = True
        else:
            self.update(chart)

    def update(self, chart: Any):
        # opcional override
        pass

@dataclass
class EqualLevelRender(RenderObject):
    equal_level: EqualLevel
    c1: Any = None
    c2: Any = None
    price: float = None
    text: str = None
    color: str = None
    width = 2
    style = "solid"
    _line = None
    _marker = None
    _created = False

    def __init__(self, equal_level:EqualLevel):
        self.equal_level = equal_level
        self.c1 = equal_level.c1
        self.c2 = equal_level.c2
        self.color ="#ffffff"
        self.text = "EQH" if self.equal_level.bullish else "EQL"
    
    def render(self, chart: Chart):
        # Línea horizontal
        if self._line is None:
            
            self._line = chart.trend_line(
                self.c1.time,
                self.c1.high,
                self.c2.time,
                self.c2.high,
                line_color=self.color,
                width=self.width,
                style=self.style
            )
        else:
            self._line.update(
                self.c1.time,
                self.c1.high,
                self.c2.time,
                self.c2.high,
                line_color=self.color,
                width=self.width,
                style=self.style
            )

        # Texto
        if self._marker is None:
            self._marker = chart.marker(
                time=self.c1.time,
                position="above" if self.text == "EQH" else "below",
                shape="arrow_up" if self.text == "EQL" else "arrow_down",
                color=self.color,
                text=self.text
            )
        else:
            self._marker.update(
                time=self.c1.time,
                text=self.text,
                color=self.color,
                position="above" if self.text == "EQH" else "below",
            )

    def delete(self, chart: Chart):
        if self._line:
            self._line.delete()
        if self._marker:
            chart.remove_marker(self._marker)


@dataclass
class StructureEventRender(RenderObject):
    structure_event: StructureEvent
    c1: Any  = None
    c2: Any  = None
    level: float  = None
    text: str = None # "BOS" | "CHOCH"
    direction: str = None  # "bullish" | "bearish"

    color: str = "#ffffff"
    width: int = 2
    style: str = "dashed"

    _line: Any = None
    _marker: Any = None
    _created = False
    
    def __init__(self, structure_event: StructureEvent):
        self.structure_event = structure_event
        self.c1 = structure_event.c1
        self.c2 = structure_event.c2
        self.text = self.structure_event.structure.value

    def render(self, chart: Any):
        if self._line is None:
            self._line = chart.trend_line(
                self.c1.time,
                self.c1.high,
                self.c2.time,
                self.c2.high,
                line_color=self.color,
                width=self.width,
                style=self.style
            )
        else:
            self._line.update(
                self.c1.time,
                self.c1.high,
                self.c2.time,
                self.c2.high,
                line_color=self.color,
                width=self.width,
                style=self.style
            )

        # Texto
        if self._marker is None:
            self._marker = chart.marker(
                time=self.c1.time,
                position="above",
                shape="square",
                color=self.color,
                text=self.text
            )
        else:
            self._marker.update(
                time=self.c1.time,
                text=self.text,
                color=self.color,
                position="above",
            )

    def update(self, chart: Any):
        self._line.update(
            start_time=self.c1.time,
            end_time=self.c2.time,
            start_value=self.level,
            end_value=self.level
        )

        self._marker.update(
            time=self.c2.time,
            text=self.event_type,
            color=self.color
        )

    def delete(self, chart: Any):
        if self._line:
            self._line.delete()
        if self._marker:
            chart.remove_marker(self._marker)


@dataclass
class OrderBlockRender(RenderObject):
    order_block: OrderBlock
    color: str= None
    fill: str = None
    _box: Any = None
    _created = False

    def __init__(self, order_block:OrderBlock):
        super().__init__()
        self.order_block = order_block
        self.start = order_block.timestamp
        self.end = self.start + timedelta(weeks=5)
        self.high = self.order_block.top
        self.low = self.order_block.bottom
        self.color = Colors.OB_BEAR
        self.fill = Colors.OB_BEAR_FILL

    def render(self, chart: Any):
        self._box = chart.box(
            self.start,
            self.low,
            self.end,
            self.high,
            color=self.color,
            fill_color=self.fill,
            width=1,
        )

    def update(self, chart: Any):
        self._box.update(
            start_time=self.start.time,
            end_time=self.end.time,
            top=self.high,
            bottom=self.low
        )

    def delete(self, chart: Any):
        if self._box:
            self._box.delete()


@dataclass
class Swing(RenderObject):
    c1: Any
    c2: Any
    swing_type: str  # HH, HL, LH, LL
    price: float

    color: str
    _marker: Any = None
    _created = False

    def render(self, chart: Any):
        self._marker = chart.marker(
            time=self.c2.time,
            position="above" if self.swing_type in ["HH", "LH"] else "below",
            shape="triangle",
            color=self.color,
            text=self.swing_type
        )

    def update(self, chart: Any):
        self._marker.update(
            time=self.c2.time,
            text=self.swing_type
        )

    def delete(self, chart: Any):
        if self._marker:
            chart.remove_marker(self._marker)


@dataclass
class FVG(RenderObject):
    c1: Any
    c2: Any
    high: float
    low: float

    direction: str  # bullish / bearish
    color: str

    _box: Any = None
    _created = False
    
    def render(self, chart: Any):
        self._box = chart.rectangle(
            start_time=self.c1.time,
            end_time=self.c2.time,
            top=self.high,
            bottom=self.low,
            color=self.color,
            fill_opacity=0.15
        )

    def update(self, chart: Any):
        self._box.update(
            start_time=self.c1.time,
            end_time=self.c2.time,
            top=self.high,
            bottom=self.low
        )

    def delete(self, chart: Any):
        if self._box:
            self._box.delete()


