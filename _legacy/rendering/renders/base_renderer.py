from __future__ import annotations

from datetime import timedelta
from typing import Any

import pandas as pd

from app.contexts import StrategyContext
from app.rendering.colors import Colors
from app.rendering.renders.structure_renderer import OrderBlockRender
from app.tradingview.types import Direction


class BaseRenderer:
    """
    Clase base para todos los renderers.

    Centraliza todas las llamadas a lightweight-charts para que el resto
    del código no tenga que conocer la API de la librería.
    """

    # longitud "infinita" hacia la derecha
    RAY_YEARS = 10

    def __init__(self, chart_manager, chart):
        self.manager = chart_manager
        self.chart = chart

        # Todos los objetos dibujados por este renderer
        self.objects: list[Any] = []

    # ------------------------------------------------------------------
    # Gestión de objetos
    # ------------------------------------------------------------------

    def clear(self):
        """Elimina todos los objetos creados por este renderer."""

        if self.objects:
            parts = [
                f"try{{if(typeof {obj.id}!=='undefined'){obj.id}.detach()}}catch(e){{}}"
                for obj in self.objects
                if obj is not None and hasattr(obj, "id")
            ]
            if parts:
                self.chart.run_script(";".join(parts))

        self.objects.clear()

    def register(self, obj):
        """Guarda un objeto para poder eliminarlo posteriormente."""

        if obj is not None:
            self.objects.append(obj)

        return obj

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------

    def bar_time(self, index: int):

        return self.manager._bar_dt(index)

    @property
    def chart_start(self):
        return self.manager._chart_start

    @property
    def chart_future(self):
        return self.manager._chart_future

    # ------------------------------------------------------------------
    # Líneas
    # ------------------------------------------------------------------

    def draw_segment(
        self,
        t1,
        price1,
        t2,
        price2=None,
        color="#ffffff",
        width=1,
        style="solid",
    ):
        """
        Dibuja un segmento entre dos velas.
        """

        if t1 is None or t2 is None:
            return None

        if price2 is None:
            price2 = price1

        obj = self.chart.trend_line(
            t1,
            price1,
            t2,
            price2,
            line_color=color,
            width=width,
            style=style,
        )

        return self.register(obj)

    # ------------------------------------------------------------------

    def draw_horizontal(
        self,
        price,
        color,
        text="",
        width=1,
        style="solid",
        axis_label=False,
    ):
        """
        Sólo para casos MUY concretos.

        Intentaremos no usarla nunca.
        """

        obj = self.chart.horizontal_line(
            price,
            color=color,
            width=width,
            style=style,
            text=text,
            axis_label_visible=axis_label,
        )

        return self.register(obj)

    # ------------------------------------------------------------------

    def draw_ray(
        self,
        start_time,
        price,
        color,
        width=2,
        style="solid",
    ):
        """
        Línea desde una vela hasta muchos años en el futuro.

        Visualmente queda igual que TradingView.
        """

        if start_time is None:
            return None

        end = start_time + timedelta(days=365 * self.RAY_YEARS)

        return self.draw_segment(
            start_time,
            price,
            end,
            price,
            color=color,
            width=width,
            style=style,
        )

    # ------------------------------------------------------------------
    # Rectángulos
    # ------------------------------------------------------------------

    def draw_box(
        self,
        left_time,
        bottom,
        top,
        border,
        fill,
        right_time=None,
        width=1,
    ):

        if left_time is None:
            left_time = self.chart_start

        if right_time is None:
            right_time = self.chart_future

        # Guarda defensiva: si right_time queda en o antes de left_time (chart_future
        # mal calculado, o un caller futuro pasando un right_time explícito incorrecto),
        # el rectángulo se dibuja hacia la IZQUIERDA en vez de hacia la derecha — empujar
        # el borde derecho a chart_future en vez de dejar que se invierta.
        if right_time is not None and left_time is not None and right_time <= left_time:
            right_time = self.chart_future if self.chart_future and self.chart_future > left_time else left_time + timedelta(days=365)


        obj = self.chart.box(
            left_time,
            bottom,
            right_time,
            top,
            color=border,
            fill_color=fill,
            width=width,
        )

        return self.register(obj)

    # ------------------------------------------------------------------
    # BOS / CHoCH
    # ------------------------------------------------------------------

    def draw_structure_line(
        self,
        start_time,
        end_time,
        level,
        color,
        dashed=False,
    ):

        style = "dashed" if dashed else "solid"

        return self.draw_segment(
            start_time,
            level,
            end_time,
            level,
            color=color,
            width=2,
            style=style,
        )

    # ------------------------------------------------------------------
    # Equal High / Equal Low
    # ------------------------------------------------------------------

    def draw_equal_level(
        self,
        start_time,
        end_time,
        level,
        color,
        text="",
    ):
        # Segmento entre los dos pivots detectados (solo ahi, no al infinito)
        self.draw_segment(start_time, level, end_time, level, color=color, width=2, style="solid")
        # Marker triangular grande con texto en el punto de detección
        pos = "below" if text == "EQL" else "above"
        marker = self.chart.marker(
            time=end_time,
            position=pos,
            shape="arrow_up" if text == "EQL" else "arrow_down",
            color=color,
            text=f" {text}",
        )
        self.register(marker)

    # ------------------------------------------------------------------
    # Order Blocks / FVG
    # ------------------------------------------------------------------
    def draw_order_block(
        self,
        start_time,
        end_time,
        top,
        bottom,
        border,
        fill,
    ):
        order_block_render = OrderBlockRender(start=start_time, end=end_time, high=top, low=bottom)
        self.objects.append(order_block_render)
        
        
    def draw_zone(
        self,
        start_time,
        end_time,
        top,
        bottom,
        border,
        fill,
    ):

        return self.draw_box(
            left_time=start_time,
            right_time=end_time,
            bottom=bottom,
            top=top,
            border=border,
            fill=fill,
        )

    # ------------------------------------------------------------------
    # Vertical Span
    # ------------------------------------------------------------------

    def draw_vertical_span(
        self,
        times,
        color,
    ):

        if times is None or len(times) == 0:
            return None

        obj = self.chart.vertical_span(
            times,
            color=color,
        )

        return self.register(obj)
    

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
