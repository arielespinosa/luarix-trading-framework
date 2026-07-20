from __future__ import annotations

from app.rendering.colors import Colors
from .base_renderer import BaseRenderer


class LevelRenderer(BaseRenderer):
    """
    Dibuja niveles permanentes.

    Estos niveles NO se redibujan continuamente como BOS, CHoCH o FVG.

    Se dibujan una única vez al iniciar el gráfico.
    """

    def __init__(self, manager, chart):
        super().__init__(manager, chart)

    # -------------------------------------------------------------

    def draw(self, context):

        if not self.manager.render_flags.get("Levels", True):
            self.clear()
            return

        self.clear()

        self.draw_annual(context)
        self.draw_semester(context)
        self.draw_fractal(context)

    # -------------------------------------------------------------
    # Annual
    # -------------------------------------------------------------

    def draw_annual(self, context):

        if context.annual_high:

            self._draw_level(
                price=context.annual_high,
                start_bar=getattr(context, "annual_high_index", None),
                color=Colors.ANNUAL_HIGH,
                label="Annual High",
            )

        if context.annual_low:

            self._draw_level(
                price=context.annual_low,
                start_bar=getattr(context, "annual_low_index", None),
                color=Colors.ANNUAL_LOW,
                label="Annual Low",
            )

    # -------------------------------------------------------------
    # Semester
    # -------------------------------------------------------------

    def draw_semester(self, context):

        if context.semester_high:

            self._draw_level(
                price=context.semester_high,
                start_bar=getattr(context, "semester_high_index", None),
                color=Colors.SEMESTER_HIGH,
                label="Semester High",
            )

        if context.semester_low:

            self._draw_level(
                price=context.semester_low,
                start_bar=getattr(context, "semester_low_index", None),
                color=Colors.SEMESTER_LOW,
                label="Semester Low",
            )

    # -------------------------------------------------------------
    # Fractal
    # -------------------------------------------------------------

    def draw_fractal(self, context):

        if not context.fractal:
            return

        if context.fractal.high is not None:

            self._draw_level(
                price=context.fractal.high,
                start_bar=getattr(context.fractal, "high_index", None),
                color=Colors.FRACTAL,
                label="Fractal High",
            )

        if context.fractal.low is not None:

            self._draw_level(
                price=context.fractal.low,
                start_bar=getattr(context.fractal, "low_index", None),
                color=Colors.FRACTAL,
                label="Fractal Low",
            )

    # -------------------------------------------------------------
    # Método interno
    # -------------------------------------------------------------

    def _draw_level(
        self,
        price,
        start_bar,
        color,
        label,
    ):
        """
        Dibuja un nivel como un trader profesional.

        Si conocemos la vela donde nació el nivel:

             ●────────────────────────────►

        Si no la conocemos, se usa chart_start.
        """

        if price is None:
            return

        if start_bar is not None:
            start_time = self.bar_time(start_bar)
        else:
            start_time = self.chart_start

        if start_time is None:
            start_time = self.chart_start

        line = self.draw_ray(
            start_time=start_time,
            price=price,
            color=color,
            width=2,
        )

        #
        # De momento no añadimos labels porque la librería
        # lightweight-charts-python no tiene una API limpia
        # para ello.
        #
        # Más adelante haremos un LabelRenderer que los dibuje
        # mediante JavaScript igual que TradingView.
        #

        return line