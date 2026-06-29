from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backtesting.colors import Colors


# ── Adaptador mínimo de timestamp ──────────────────────────────────────────────

class _Point:
    """Envuelve un pd.Timestamp para exponerlo como .time."""
    __slots__ = ("time",)

    def __init__(self, t):
        self.time = t


# ── Clases base de rendering ────────────────────────────────────────────────────

@dataclass
class RenderObject:
    _created: bool

    def ___init__(self):
        self._created = False

    def render(self, chart: Any):
        raise NotImplementedError

    def delete(self, chart: Any):
        raise NotImplementedError

    def sync(self, chart: Any):
        if not self._created:
            self.render(chart)
            self._created = True
        else:
            self.update(chart)

    def update(self, chart: Any):
        pass


# ── Elementos visuales ──────────────────────────────────────────────────────────

@dataclass
class EqualLevel(RenderObject):
    """
    Línea horizontal entre dos pivots iguales.

    Dibuja:
        - TrendLine de c1 → c2  (span histórico)
        - RayLine    de c2 → ∞  (nivel activo, con text label en el chart)
    """
    c1: Any        # objeto con .time  (pivot más antiguo)
    c2: Any        # objeto con .time  (pivot más reciente)
    price: float
    text: str      # "EQL" | "EQH"
    color: str
    width: int = 1
    style: str = "dotted"

    _line = None   # TrendLine
    _ray  = None   # RayLine

    def render(self, chart: Any):
        self._line = chart.trend_line(
            start_time=self.c1.time,
            start_value=self.price,
            end_time=self.c2.time,
            end_value=self.price,
            line_color=self.color,
            width=self.width,
            style=self.style,
        )
        self._ray = chart.ray_line(
            self.c2.time,
            self.price,
            color=self.color,
            width=self.width,
            style=self.style,
            text=self.text,
        )

    def delete(self, chart: Any):
        if self._line:
            self._line.delete()
            self._line = None
        if self._ray:
            self._ray.delete()
            self._ray = None


@dataclass
class StructureEvent(RenderObject):
    """BOS o CHoCH: línea de pivot a ruptura + marker con el tipo."""
    c1: Any        # pivot (inicio)
    c2: Any        # ruptura (fin)
    level: float
    event_type: str   # "BOS" | "CHOCH"
    direction: str    # "bullish" | "bearish"
    color: str
    width: int = 2
    style: str = "dashed"

    _line: Any = None
    _label: Any = None

    def render(self, chart: Any):
        self._line = chart.trend_line(
            start_time=self.c1.time,
            start_value=self.level,
            end_time=self.c2.time,
            end_value=self.level,
            line_color=self.color,
            width=self.width,
            style=self.style,
        )
        self._label = chart.marker(
            time=self.c2.time,
            position="above" if self.direction == "bearish" else "below",
            shape="square",
            color=self.color,
            text=self.event_type,
        )

    def update(self, chart: Any):
        if self._line:
            self._line.update(
                start_time=self.c1.time,
                end_time=self.c2.time,
                start_value=self.level,
                end_value=self.level,
            )

    def delete(self, chart: Any):
        if self._line:
            self._line.delete()
            self._line = None
        if self._label:
            chart.remove_marker(self._label)
            self._label = None


@dataclass
class OrderBlock(RenderObject):
    """Rectángulo de Order Block."""
    start: Any     # objeto con .time
    end: Any       # objeto con .time  (chart_future si está activo)
    high: float
    low: float
    direction: str  # "bullish" | "bearish"
    color: str
    fill_color: str

    _box: Any = None

    def render(self, chart: Any):
        self._box = chart.box(
            start_time=self.start.time,
            start_value=self.low,
            end_time=self.end.time,
            end_value=self.high,
            color=self.color,
            fill_color=self.fill_color,
            width=1,
        )

    def update(self, chart: Any):
        if self._box:
            self._box.update(
                start_time=self.start.time,
                end_time=self.end.time,
                start_value=self.low,
                end_value=self.high,
            )

    def delete(self, chart: Any):
        if self._box:
            self._box.delete()
            self._box = None


@dataclass
class FVG(RenderObject):
    """Fair Value Gap: rectángulo entre dos velas."""
    c1: Any
    c2: Any
    high: float
    low: float
    direction: str  # "bullish" | "bearish"
    color: str
    fill_color: str

    _box: Any = None

    def render(self, chart: Any):
        self._box = chart.box(
            start_time=self.c1.time,
            start_value=self.low,
            end_time=self.c2.time,
            end_value=self.high,
            color=self.color,
            fill_color=self.fill_color,
            width=1,
        )

    def update(self, chart: Any):
        if self._box:
            self._box.update(
                start_time=self.c1.time,
                end_time=self.c2.time,
                start_value=self.low,
                end_value=self.high,
            )

    def delete(self, chart: Any):
        if self._box:
            self._box.delete()
            self._box = None


@dataclass
class Swing(RenderObject):
    """Pivot swing: HH / HL / LH / LL marcado en el chart."""
    c1: Any
    swing_type: str  # "HH" | "HL" | "LH" | "LL"
    price: float
    color: str

    _marker: Any = None

    def render(self, chart: Any):
        self._marker = chart.marker(
            time=self.c1.time,
            position="above" if self.swing_type in ("HH", "LH") else "below",
            shape="triangle",
            color=self.color,
            text=self.swing_type,
        )

    def update(self, chart: Any):
        pass

    def delete(self, chart: Any):
        if self._marker:
            chart.remove_marker(self._marker)
            self._marker = None


# ── StructureRenderer ───────────────────────────────────────────────────────────

class StructureRenderer:
    """
    Renderiza la estructura dinámica del mercado usando el patrón RenderObject.

    Cada elemento visual es autocontenido (render / delete / update).
    No depende de BaseRenderer.
    """

    def __init__(self, manager, chart, is_daily: bool):
        self.manager  = manager
        self.chart    = chart
        self.is_daily = is_daily
        self._objects: list[RenderObject] = []

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------

    def clear(self):
        for obj in self._objects:
            obj.delete(self.chart)
        self._objects.clear()

    def draw(self, context):
        self.clear()
        flags = self.manager.render_flags

        if flags.get("EQL", True):
            self._draw_eql(context)

        if flags.get("EQH", True):
            self._draw_eqh(context)

        # Pendientes de prueba:
        # if flags.get("BOS",    True): self._draw_bos(context)
        # if flags.get("CHoCH",  True): self._draw_choch(context)
        # if flags.get("OB",     True): self._draw_ob(context)
        # if flags.get("FVG",    True): self._draw_fvg(context)
        # if flags.get("TZ",     True): self._draw_tz(context)

    # ------------------------------------------------------------------
    # Equal Lows / Highs
    # ------------------------------------------------------------------

    def _draw_eql(self, context):
        for data in context.equal_lows:
            if not data.first_time or not data.second_time:
                continue
            obj = EqualLevel(
                c1=_Point(data.first_time),
                c2=_Point(data.second_time),
                price=data.price,
                text="EQL",
                color=Colors.EQL_LOW,
            )
            obj.render(self.chart)
            self._objects.append(obj)

    def _draw_eqh(self, context):
        for data in context.equal_highs:
            if not data.first_time or not data.second_time:
                continue
            obj = EqualLevel(
                c1=_Point(data.first_time),
                c2=_Point(data.second_time),
                price=data.price,
                text="EQH",
                color=Colors.EQL_HIGH,
            )
            obj.render(self.chart)
            self._objects.append(obj)

    # ------------------------------------------------------------------
    # BOS / CHoCH  (pendiente de prueba)
    # ------------------------------------------------------------------

    # def _draw_bos(self, context): ...
    # def _draw_choch(self, context): ...

    # ------------------------------------------------------------------
    # Order Blocks  (pendiente de prueba)
    # ------------------------------------------------------------------

    # def _draw_ob(self, context): ...

    # ------------------------------------------------------------------
    # Fair Value Gaps  (pendiente de prueba)
    # ------------------------------------------------------------------

    # def _draw_fvg(self, context): ...

    # ------------------------------------------------------------------
    # Trend Zones  (pendiente de prueba)
    # ------------------------------------------------------------------

    # def _draw_tz(self, context): ...
