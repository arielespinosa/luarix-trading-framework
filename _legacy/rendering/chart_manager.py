from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timedelta

import pandas as pd
from lightweight_charts import Chart

from app.rendering.colors import Colors
from app.rendering.renders.base_renderer import StructureRenderer
from app.rendering.renders.level_renderer import LevelRenderer
from app.rendering.utils import candle_to_bar, prep_df


_UTC_FMT = (
    "(time, tickMarkType, locale) => {"
    " const d = new Date(time * 1000);"
    " const p = n => String(n).padStart(2,'0');"
    " return d.getUTCFullYear()+'-'+p(d.getUTCMonth()+1)+'-'+p(d.getUTCDate())"
    "        +' '+p(d.getUTCHours())+':'+p(d.getUTCMinutes()); }"
)


class ChartManager:
    """
    Gestiona el layout dual (diario izquierda / 4h derecha) usando los
    renderers desacoplados de app/rendering/renders/.
    """

    def __init__(self, config):
        self._config = config

        self._chart_1d = None
        self._chart_4h = None
        self._df_1d: pd.DataFrame | None = None
        self._df_4h: pd.DataFrame | None = None
        self._chart_start = None
        self._chart_future = None

        self._level_1d: LevelRenderer | None = None
        self._level_4h: LevelRenderer | None = None
        self._struct_1d: StructureRenderer | None = None
        self._struct_4h: StructureRenderer | None = None

        self._n_tp = 0
        self._n_sl = 0
        self._capital = config.INITIAL_CAPITAL
        self._trade_4h: dict = {}  # entry_id → {limit, tp, sl, markers}

        self.render_flags: dict[str, bool] = {
            "BOS": True, "CHoCH": True,
            "EQL": True, "EQH":   True,
            "OB":  True, "FVG":   True,
            "TZ":  True, "Levels": True,
        }
        self._last_context = None
        self._play_event = threading.Event()  # starts cleared → paused by default

    # ── Interfaz requerida por BaseRenderer ──────────────────────────────────

    def _bar_dt(self, idx):
        """Convierte un bar_index (daily df, 0-based) a pd.Timestamp."""
        if self._df_1d is None or idx is None:
            return None
        idx = int(idx)
        if idx < 0 or idx >= len(self._df_1d):
            return None
        return self._df_1d.iloc[idx]["date"]

    # ── Inicialización ────────────────────────────────────────────────────────

    def initialize(self, df_1d: pd.DataFrame, df_4h: pd.DataFrame,
                   context, start_idx_1d: int, start_idx_4h: int):
        self._df_1d = df_1d
        self._df_4h = df_4h
        self._chart_start  = df_1d["date"].min()
        # chart_future es el borde derecho "infinito" usado por draw_box()/draw_ray()
        # para los rectángulos (Order Blocks) y rayos (niveles) cuando no se pasa un
        # right_time explícito. Antes se calculaba solo como "última vela del dataset
        # + 365 días" usando .iloc[-1] (asume el df ya ordenado ascendente — si no lo
        # está, o si el dataset no llega hasta hoy, el borde derecho podía quedar ANTES
        # que el left_time de algún elemento, haciendo que el rectángulo se dibuje hacia
        # la izquierda en vez de hacia la derecha). Fix: usar .max() (no depende del
        # orden de las filas) y además garantizar que llegue al menos hasta el 31/12 del
        # año en curso (fecha real, no la del dataset), para que el rectángulo abierto
        # siempre se vea extendiéndose hacia la derecha sin importar qué tan reciente
        # sea la última vela cargada.
        dataset_future = df_1d["date"].max() + timedelta(days=365)
        # df_1d["date"] viene tz-aware en UTC (pd.to_datetime(..., utc=True) en
        # pipeline_backtest_v3.py) — year_end debe serlo también, si no max() revienta
        # con "Cannot compare tz-naive and tz-aware timestamps".
        year_end = pd.Timestamp(datetime(datetime.now().year, 12, 31), tz="UTC")
        self._chart_future = max(dataset_future, year_end)

        # ── Layout dual ──────────────────────────────────────────────────────
        self._chart_1d = Chart(
            width=self._config.CHART_WIDTH,
            height=self._config.CHART_HEIGHT,
            inner_width=0.5,
            inner_height=1.0,
        )
        self._chart_4h = self._chart_1d.create_subchart(
            position="right",
            width=0.5,
            height=1.0,
        )

        # ── Estilos ──────────────────────────────────────────────────────────
        for ch in (self._chart_1d, self._chart_4h):
            ch.layout(background_color="#131722", text_color="#cccccc", font_size=12)
            ch.grid(vert_enabled=False, horz_enabled=True)
            ch.candle_style(
                up_color="#26a69a", down_color="#ef5350",
                border_up_color="#26a69a", border_down_color="#ef5350",
                wick_up_color="#26a69a", wick_down_color="#ef5350",
            )
            ch.run_script(
                f"{ch.id}.chart.applyOptions({{"
                f"  localization: {{ timeFormatter: {_UTC_FMT} }},"
                f"  timeScale: {{ tickMarkFormatter: {_UTC_FMT} }}"
                f"}})"
            )

        # ── Topbar ───────────────────────────────────────────────────────────
        self._chart_1d.topbar.textbox("sym",     f"  {self._config.SYMBOL} · Diario")
        self._chart_1d.topbar.textbox("capital", f"Capital: ${self._config.INITIAL_CAPITAL:.2f}")
        self._chart_1d.topbar.textbox("stats",   "TP: 0W  SL: 0L  PnL: $0.00")
        self._chart_4h.topbar.textbox("sym4h",   f"  {self._config.SYMBOL} · 4h")
        self._chart_4h.topbar.textbox("score",   "Score: —")

        # Fila 2 en chart_1d: controles alineados a la derecha (CSS los moverá a fila 2)
        self._chart_1d.topbar.button(
            "PLAY", "Play",
            separator=False,
            align="right",
            toggle=True,
            func=self._on_play_toggle,
        )
        _TOGGLES = ["BOS", "CHoCH", "EQL", "EQH", "OB", "FVG", "TZ", "Levels"]
        for _i, _name in enumerate(_TOGGLES):
            self._chart_1d.topbar.button(
                _name, _name,
                separator=(_i == 0),  # separador solo antes de BOS
                align="right",
                toggle=True,
                func=self._make_toggle(_name),
            )

        # Layout dos filas: aplica después de que el DOM esté listo
        _tb1 = self._chart_1d.topbar.id
        _tb4 = self._chart_4h.topbar.id
        _ch1 = self._chart_1d.id
        _ch4 = self._chart_4h.id
        self._chart_1d.run_script(f"""
        setTimeout(function() {{
            var ROW2_H = 34;
            var SEP_COLOR = '#2a2d3a';

            var tb1 = {_tb1}._div;
            if (tb1 && tb1.children.length >= 2) {{
                tb1.style.flexWrap = 'wrap';
                tb1.children[0].style.flex = '1 0 100%';
                tb1.children[0].style.borderBottom = '1px solid ' + SEP_COLOR;
                tb1.children[1].style.flex = '1 0 100%';
                tb1.children[1].style.justifyContent = 'flex-start';
            }}

            var tb4 = {_tb4}._div;
            if (tb4) {{
                tb4.style.flexWrap = 'wrap';
                tb4.children[0].style.flex = '1 0 100%';
                tb4.children[0].style.borderBottom = '1px solid ' + SEP_COLOR;
                var sp = document.createElement('div');
                sp.style.flex = '1 0 100%';
                sp.style.height = ROW2_H + 'px';
                tb4.appendChild(sp);
            }}

            {_ch1}.reSize();
            {_ch4}.reSize();
        }}, 150);
        """)

        # ── Histórico completo hasta start_idx ───────────────────────────────
        hist_1d = prep_df(df_1d.iloc[:start_idx_1d])
        hist_4h = prep_df(df_4h.iloc[:start_idx_4h])
        if not hist_1d.empty:
            self._chart_1d.set(hist_1d)
        if not hist_4h.empty:
            self._chart_4h.set(hist_4h)

        # ── Renderers ────────────────────────────────────────────────────────
        self._level_1d  = LevelRenderer(self, self._chart_1d)
        self._level_4h  = LevelRenderer(self, self._chart_4h)
        self._struct_1d = StructureRenderer(self, self._chart_1d, is_daily=True)
        self._struct_4h = StructureRenderer(self, self._chart_4h, is_daily=False)

        # self._level_1d.draw(context)
        # self._level_4h.draw(context)
        self.redraw_structure(context)

    def start_display(self):
        """Inicia el webview (non-blocking). Llamar ANTES del hilo de simulación."""
        self._chart_1d.show(block=False)

    def run_event_loop(self):
        """Bloquea el hilo principal en el event loop del chart."""
        asyncio.run(self._chart_1d.show_async())

    # ── Actualización de velas ────────────────────────────────────────────────

    def update_1d(self, row: pd.Series):
        self._chart_1d.update(pd.Series(candle_to_bar(row)))

    def update_4h(self, row: pd.Series):
        self._chart_4h.update(pd.Series(candle_to_bar(row)))

    # ── Estructura IPDA ───────────────────────────────────────────────────────

    def redraw_structure(self, context):
        """Añade SOLO elementos nuevos de estructura — no limpia lo existente."""
        self._last_context = context
        self._struct_1d.draw_new(context)
        self._struct_4h.draw_new(context)

    # ── Toggle callbacks ──────────────────────────────────────────────────────

    def _on_play_toggle(self, chart):
        if self._chart_1d.topbar["PLAY"].value:
            self._play_event.set()
        else:
            self._play_event.clear()

    def wait_for_play(self):
        """Bloquea el hilo de simulación mientras el usuario no haya pulsado Play."""
        self._play_event.wait()

    def _make_toggle(self, flag_name: str):
        def callback(chart):
            self.render_flags[flag_name] = self._chart_1d.topbar[flag_name].value
            self._redraw_all()
        return callback

    def _redraw_all(self):
        if self._last_context is None:
            return
        self._level_1d.draw(self._last_context)
        self._level_4h.draw(self._last_context)
        self._struct_1d.draw(self._last_context)
        self._struct_4h.draw(self._last_context)

    # ── Eventos de trading ────────────────────────────────────────────────────

    def on_signal(self, signal_id: str, signal_dt, ob, eql, score: int,
                  entry_slots: dict, direction: str = "LONG"):
        pos = "above" if direction == "SHORT" else "below"
        arr = "arrow_down" if direction == "SHORT" else "arrow_up"
        m_id = self._chart_4h.marker(
            time=signal_dt, position=pos, shape=arr,
            color=Colors.SIGNAL, text=f"{direction} s={score}",
        )
        labels = {"first_30": "E1 30%", "mid_40": "E2 40%", "last_30": "E3 30%"}
        for slot, entry in entry_slots.items():
            if entry is None:
                continue
            entry_id = f"{signal_id}_{slot}"
            line = self._chart_4h.horizontal_line(
                entry.price, color=Colors.ENTRY, width=1, style="dashed",
                text=f"{labels.get(slot, slot)} {entry.price:.4f}",
                axis_label_visible=True,
            )
            self._trade_4h[entry_id] = {
                "limit": line, "tp": None, "sl": None, "markers": [m_id],
            }
        self._chart_4h.topbar["score"].set(f"Score: {score}  EQL: {eql}  OB: {ob}")

    def on_fill(self, entry_id: str, slot: str, fill_price: float,
                tp_price: float, sl_price: float, candle_dt):
        m_id = self._chart_4h.marker(
            time=candle_dt, position="above", shape="circle",
            color=Colors.FILL, text=f"FILL {fill_price:.2f}",
        )
        td = self._trade_4h.get(entry_id, {})
        if td.get("limit"):
            try:
                td["limit"].delete()
            except Exception:
                pass
            td["limit"] = None
        td["tp"] = self._chart_4h.horizontal_line(
            tp_price, color=Colors.TP, width=1, style="dashed",
            text=f"TP {tp_price:.4f}", axis_label_visible=True,
        )
        td["sl"] = self._chart_4h.horizontal_line(
            sl_price, color=Colors.SL, width=1, style="dashed",
            text=f"SL {sl_price:.4f}", axis_label_visible=True,
        )
        td.setdefault("markers", []).append(m_id)
        self._trade_4h[entry_id] = td

    def on_tp_hit(self, entry_id: str, exit_price: float, pnl: float, candle_dt):
        self._close_trade(entry_id, exit_price, candle_dt,
                          Colors.TP, "arrow_up", f"TP +${pnl:.2f}")
        self._n_tp += 1
        self._update_stats()

    def on_sl_hit(self, entry_id: str, exit_price: float, pnl: float, candle_dt):
        self._close_trade(entry_id, exit_price, candle_dt,
                          Colors.SL, "arrow_down", f"SL ${pnl:.2f}")
        self._n_sl += 1
        self._update_stats()

    def update_capital(self, capital: float):
        self._capital = capital
        self._update_stats()

    # ── Privados ──────────────────────────────────────────────────────────────

    def _close_trade(self, entry_id: str, exit_price: float, candle_dt,
                     color: str, shape: str, text: str):
        td = self._trade_4h.get(entry_id, {})
        for key in ("limit", "tp", "sl"):
            if td.get(key):
                try:
                    td[key].delete()
                except Exception:
                    pass
                td[key] = None
        m_id = self._chart_4h.marker(
            time=candle_dt, position="above", shape=shape,
            color=color, text=f"{text} {exit_price:.2f}",
        )
        td.setdefault("markers", []).append(m_id)
        self._trade_4h[entry_id] = td

    def _update_stats(self):
        pnl = self._capital - self._config.INITIAL_CAPITAL
        win_rate_pct = self._n_tp / max(self._n_tp + self._n_sl, 1) * 100
        self._chart_1d.topbar["capital"].set(f"Capital: ${self._capital:.2f}")
        self._chart_1d.topbar["stats"].set(
            f"TP: {self._n_tp}W  SL: {self._n_sl}L  WR: {win_rate_pct:.0f}%  PnL: ${pnl:+.2f}"
        )
