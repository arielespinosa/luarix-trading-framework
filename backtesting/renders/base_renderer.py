from __future__ import annotations

from datetime import timedelta
from typing import Any

from backtesting.renders.structure_renderer import OrderBlockRender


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