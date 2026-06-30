from __future__ import annotations
from typing import Any

import pandas as pd

from backtesting.colors import Colors
from models import StrategyContext
from .base_renderer import BaseRenderer

from app.tradingview.types import Direction

from dataclasses import dataclass
from datetime import datetime

from lightweight_charts import Chart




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
    c1: Any
    c2: Any
    price: float
    text: str
    color: str
    width = 2
    style = "solid"
    _line = None
    _marker = None
    _created = False
    
    def render(self, chart: Chart):

        # Línea horizontal
        if self._line is None:
            self._line = chart.trend_line(
                start_time=self.c1.time,
                start_value=self.c1.high,
                end_time=self.c2.time,
                end_value=self.c2.high,
                line_color=self.color,
                width=self.width,
                style=self.style
            )
        else:
            self._line.update(
                start_time=self.c1.time,
                start_value=self.c1.high,
                end_time=self.c2.time,
                end_value=self.c2.high,
            )

        # Texto
        if self._marker is None:
            self._marker = chart.marker(
                time=self.c1.time,
                position="above" if self.text == "EQH" else "below",
                shape="circle",
                color=self.color,
                text=self.text
            )
        else:
            self._marker.update(
                time=self.c1.time,
                text=self.text,
                color=self.color,
                position="above" if self.text == "EQH" else "below"
            )

    def delete(self, chart: Chart):
        if self._line:
            self._line.delete()
        if self._marker:
            chart.remove_marker(self._marker)


@dataclass
class StructureEventRender(RenderObject):
    c1: Any
    c2: Any
    level: float
    event_type: str  # "BOS" | "CHOCH"
    direction: str   # "bullish" | "bearish"

    color: str
    width: int = 2
    style: str = "dashed"

    _line: Any = None
    _label: Any = None
    _created = False

    def render(self, chart: Any):
        self._line = chart.trend_line(
            start_time=self.c1.time,
            start_value=self.level,
            end_time=self.c2.time,
            end_value=self.level,
            line_color=self.color,
            width=self.width,
            style=self.style
        )

        self._label = chart.marker(
            time=self.c2.time,
            position="above" if self.direction == "bearish" else "below",
            shape="square",
            color=self.color,
            text=self.event_type
        )

    def update(self, chart: Any):
        self._line.update(
            start_time=self.c1.time,
            end_time=self.c2.time,
            start_value=self.level,
            end_value=self.level
        )

        self._label.update(
            time=self.c2.time,
            text=self.event_type,
            color=self.color
        )

    def delete(self, chart: Any):
        if self._line:
            self._line.delete()
        if self._label:
            chart.remove_marker(self._label)


@dataclass
class OrderBlockRender(RenderObject):
    start: Any
    end: Any
    high: float
    low: float
    direction: str  # bullish / bearish
    color: str

    _box: Any = None
    _created = False

    def render(self, chart: Any):
        self._box = chart.rectangle(
            start_time=self.start.time,
            end_time=self.end.time,
            top=self.high,
            bottom=self.low,
            color=self.color,
            fill_opacity=0.2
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


class StructureRenderer(BaseRenderer):
    """
    Renderiza toda la estructura dinámica del mercado.

    Se encarga de:

        • Equal Highs
        • Equal Lows
        • BOS
        • CHoCH
        • Order Blocks
        • Fair Value Gaps
        • Trend Zones

    No renderiza:

        • Entradas
        • Stops
        • Take Profits
        • Annual/Semester levels

    El renderizado es ACUMULATIVO: draw() dibuja desde cero, draw_new()
    solo añade elementos no dibujados antes.
    """

    def __init__(self, manager, chart, is_daily: bool):

        super().__init__(manager, chart)

        self.is_daily = is_daily
        self._drawn_ids: set = set()

    @staticmethod
    def _is_bull(direction) -> bool:
        """OB/FVG.direction es int (1/-1); BOS/CHoCH.direction es Direction enum."""
        return direction == 1 or direction == Direction.BULLISH

    def _ts(self, obj, ts_attr: str, idx_attr: str):
        """
        Devuelve el timestamp para dibujar, prefiriendo el campo de fecha real
        (ts_attr) sobre la conversión bar_index → _bar_dt (idx_attr).
        """
        ts = getattr(obj, ts_attr, None)
        if ts is not None:
            return ts
        idx = getattr(obj, idx_attr, None)
        return self.bar_time(idx)

    # ================================================================
    # ID único para cada elemento
    # ================================================================

    def _eql_id(self, eql):
        p = getattr(eql, "price", 0)
        s = getattr(eql, "first_time", None) or getattr(eql, "first_index", 0)
        e = getattr(eql, "second_time", None) or getattr(eql, "second_index", 0)
        return f"eql_{s}_{e}_{p}"

    def _eqh_id(self, eqh):
        p = getattr(eqh, "price", 0)
        s = getattr(eqh, "first_time", None) or getattr(eqh, "first_index", 0)
        e = getattr(eqh, "second_time", None) or getattr(eqh, "second_index", 0)
        return f"eqh_{s}_{e}_{p}"

    def _ob_id(self, ob):
        return f"ob_{getattr(ob, 'top', 0)}_{getattr(ob, 'bottom', 0)}_{getattr(ob, 'timestamp', 0) or getattr(ob, 'bar_index', 0)}"

    def _fvg_id(self, fvg):
        return f"fvg_{getattr(fvg, 'top', 0)}_{getattr(fvg, 'bottom', 0)}_{getattr(fvg, 'left_time', 0) or getattr(fvg, 'left_index', 0)}"

    def _bos_id(self, bos):
        p = getattr(getattr(bos, "pivot", None), "level", 0)
        return f"bos_{p}_{getattr(bos, 'broken_time', 0) or getattr(bos, 'broken_index', 0)}"

    def _choch_id(self, choch):
        p = getattr(getattr(choch, "pivot", None), "level", 0)
        return f"choch_{p}_{getattr(choch, 'broken_time', 0) or getattr(choch, 'broken_index', 0)}"

    # ================================================================
    # PUBLIC
    # ================================================================

    def draw(self, context):
        """Limpia todo y redibuja desde cero (para inicialización)."""
        self.clear()
        self._drawn_ids.clear()
        self._draw_all(context)

    def draw_new(self, context):
        """Solo añade elementos no dibujados antes."""
        self._draw_all(context)

    def _draw_all(self, context):
        self.draw_equal_lows(context)
        self.draw_equal_highs(context)
        self.draw_order_blocks(context)
        # self.draw_fair_value_gaps(context)
        # self.draw_bos(context)
        # self.draw_choch(context)
        # self.draw_trend_zones(context)

    # ================================================================
    # Equal Lows
    # ================================================================

    def draw_equal_lows(self, context):

        if not self.manager.render_flags.get("EQL", True):
            return

        for eql in context.equal_lows:

            eid = self._eql_id(eql)
            if eid in self._drawn_ids:
                continue

            price = getattr(eql, "price", None)

            if price is None:
                continue

            first = self._ts(eql, "first_time", "first_index")
            second = self._ts(eql, "second_time", "second_index")

            if first is None or second is None:
                continue

            self.draw_equal_level(
                start_time=first,
                end_time=second,
                level=price,
                color=Colors.EQL_LOW,
                text="EQL",
            )
            self._drawn_ids.add(eid)

    # ================================================================
    # Equal Highs
    # ================================================================

    def draw_equal_highs(self, context):

        if not self.manager.render_flags.get("EQH", True):
            return

        for eqh in context.equal_highs:

            eid = self._eqh_id(eqh)
            if eid in self._drawn_ids:
                continue

            price = getattr(eqh, "price", None)

            if price is None:
                continue

            first = self._ts(eqh, "first_time", "first_index")
            second = self._ts(eqh, "second_time", "second_index")

            if first is None or second is None:
                continue

            self.draw_equal_level(
                start_time=first,
                end_time=second,
                level=price,
                color=Colors.EQL_HIGH,
                text="EQH",
            )
            self._drawn_ids.add(eid)

    # ================================================================
    # Order Blocks
    # ================================================================

    def draw_order_blocks(self, context: StrategyContext):

        if not self.manager.render_flags.get("OB", True):
            return

        for ob in context.order_blocks:

            oid = self._ob_id(ob)
            if oid in self._drawn_ids:
                continue

            top = getattr(ob, "top", None)
            bottom = getattr(ob, "bottom", None)

            if top is None or bottom is None:
                continue

            if getattr(ob, "mitigated", False):
                continue

            start = self._ts(ob, "timestamp", "bar_index")
            end_time = context.last_daily_candle_datetime
            direction = getattr(ob, "direction", 1)

            if self._is_bull(direction):
                border = Colors.OB_BULL
                fill = Colors.OB_BULL_FILL
            else:
                border = Colors.OB_BEAR
                fill = Colors.OB_BEAR_FILL
            
            self.draw_zone(
                start_time=start,
                end_time=end_time,
                top=top,
                bottom=bottom,
                border=border,
                fill=fill,
            )
            self._drawn_ids.add(oid)

    # ================================================================
    # Fair Value Gaps
    # ================================================================

    def draw_fair_value_gaps(self, context):

        if not self.manager.render_flags.get("FVG", True):
            return

        for fvg in context.fair_value_gaps:

            top = getattr(fvg, "top", None)
            bottom = getattr(fvg, "bottom", None)

            if top is None or bottom is None:
                continue

            if getattr(fvg, "filled", False):
                continue

            start = self._ts(fvg, "left_time", "left_index")

            direction = getattr(fvg, "direction", 1)

            if self._is_bull(direction):

                border = Colors.FVG_BULL
                fill = Colors.FVG_BULL_FILL

            else:

                border = Colors.FVG_BEAR
                fill = Colors.FVG_BEAR_FILL

            self.draw_zone(
                start_time=start,
                top=top,
                bottom=bottom,
                border=border,
                fill=fill,
            )

    # ================================================================
    # BOS
    # ================================================================

    def draw_bos(self, context):

        if not self.manager.render_flags.get("BOS", True):
            return

        for bos in context.bos:

            pivot = getattr(bos, "pivot", None)

            if pivot is None:
                continue

            level = getattr(pivot, "level", None)

            if level is None:
                continue

            start = self._ts(pivot, "timestamp", "bar_index")
            end   = self._ts(bos,   "broken_time", "broken_index")

            if start is None:
                continue

            direction = getattr(
                bos,
                "direction",
                Direction.BULLISH,
            )

            color = (
                Colors.BOS_BULL
                if direction == Direction.BULLISH
                else Colors.BOS_BEAR
            )

            if end is not None:

                self.draw_structure_line(
                    start_time=start,
                    end_time=end,
                    level=level,
                    color=color,
                    dashed=False,
                )

            else:

                self.draw_ray(
                    start_time=start,
                    price=level,
                    color=color,
                    width=2,
                )

    # ================================================================
    # CHoCH
    # ================================================================

    def draw_choch(self, context):

        if not self.manager.render_flags.get("CHoCH", True):
            return

        for choch in context.choch:

            pivot = getattr(choch, "pivot", None)

            if pivot is None:
                continue

            level = getattr(pivot, "level", None)

            if level is None:
                continue

            start = self._ts(pivot, "timestamp", "bar_index")
            end   = self._ts(choch, "broken_time", "broken_index")

            if start is None:
                continue

            direction = getattr(
                choch,
                "direction",
                Direction.BULLISH,
            )

            color = (
                Colors.CHOCH_BULL
                if direction == Direction.BULLISH
                else Colors.CHOCH_BEAR
            )

            if end is not None:

                self.draw_structure_line(
                    start_time=start,
                    end_time=end,
                    level=level,
                    color=color,
                    dashed=True,
                )

            else:

                self.draw_ray(
                    start_time=start,
                    price=level,
                    color=color,
                    width=2,
                    style="dashed",
                )


    # ================================================================
    # Trend Zones
    # ================================================================

    def draw_trend_zones(self, context):

        if not self.manager.render_flags.get("TZ", True):
            return

        df_daily = self.manager._df_1d
        df_ref = df_daily if self.is_daily else self.manager._df_4h

        if df_daily is None or df_ref is None:
            return

        future = self.chart_future

        for zone in context.trend_zones:

            direction = getattr(zone, "direction", None)

            if direction is None:
                continue

            # Prefer stored timestamps; fall back to bar_index lookup
            start_time = getattr(zone, "start_time", None)
            if start_time is None:
                start_index = getattr(zone, "start_index", None)
                if start_index is None:
                    continue
                try:
                    start_time = df_daily.iloc[int(start_index)]["date"]
                except Exception:
                    continue

            end_time = getattr(zone, "end_time", None)
            if end_time is None:
                end_index = getattr(zone, "end_index", None)
                if end_index is not None:
                    try:
                        if int(end_index) < len(df_daily):
                            end_time = df_daily.iloc[int(end_index)]["date"]
                    except Exception:
                        pass
                if end_time is None:
                    end_time = future

            try:

                mask = (
                    (df_ref["date"] >= start_time)
                    & (df_ref["date"] <= end_time)
                )

                span_times = pd.DatetimeIndex(
                    df_ref.loc[mask, "date"]
                )

                if len(span_times) == 0:
                    continue

                color = (
                    Colors.TREND_B
                    if direction == Direction.BULLISH
                    else Colors.TREND_R
                )

                self.draw_vertical_span(
                    span_times,
                    color,
                )

            except Exception:
                continue
