"""Conversión de DataFrame -> elementos de chart (marker/line/box/multiline_series).

Portado 1:1 desde fastapi_server/services/visual_elements.py -- mismo shape
de respuesta a propósito (el frontend ya tiene los tipos TS para esto, no
hay ninguna razón para inventar un contrato nuevo). El DataFrame de entrada
DEBE estar indexado por fecha (`df.set_index("date")`, ver views.py) para que
`df.iterrows()`/`row.name` den timestamps reales, no posiciones enteras.
"""

from typing import Any

import numpy as np
import pandas as pd


def _iso(ts: Any) -> str:
    if isinstance(ts, pd.Timestamp):
        return ts.isoformat()
    return pd.Timestamp(ts).isoformat()


def _num(value: Any) -> float:
    if isinstance(value, np.generic):
        value = value.item()
    return float(value)


def _marker(time: Any, price: Any, sub_kind: str) -> dict:
    return {"kind": "marker", "sub_kind": sub_kind, "time": _iso(time), "price": _num(price)}


def _line(time1: Any, price1: Any, time2: Any, price2: Any, sub_kind: str, *, direction: int | None = None) -> dict:
    element = {
        "kind": "line",
        "sub_kind": sub_kind,
        "time1": _iso(time1),
        "price1": _num(price1),
        "time2": _iso(time2),
        "price2": _num(price2),
    }
    if direction is not None:
        element["direction"] = int(direction)
    return element


def _box(
    time1: Any, price1: Any, time2: Any, price2: Any, sub_kind: str, direction: int, *, filled: bool | None = None
) -> dict:
    element = {
        "kind": "box",
        "sub_kind": sub_kind,
        "time1": _iso(time1),
        "price1": _num(price1),
        "time2": _iso(time2),
        "price2": _num(price2),
        "direction": int(direction),
    }
    if filled is not None:
        element["filled"] = bool(filled)
    return element


def _series_points(df: pd.DataFrame, column: str) -> list[dict]:
    points = []
    for time, value in df[column].items():
        if pd.isna(value):
            continue
        points.append({"time": _iso(time), "value": _num(value)})
    return points


def _multiline_element(df: pd.DataFrame, lines: list[tuple[str, str, str]], extra: dict | None = None) -> dict:
    element = {
        "kind": "multiline_series",
        "lines": [{"key": key, "label": label, "data": _series_points(df, column)} for key, label, column in lines],
    }
    if extra:
        element.update(extra)
    return element


def convert_swings(swing_high: pd.DataFrame, swing_low: pd.DataFrame) -> list[dict]:
    """Antes recibía el DataFrame COMBINADO de `df.smc.swings()` -- distinto
    de las funciones ATÓMICAS que usan los executors del workflow
    (`SwingHighExecutor`/`SwingLowExecutor`: `swing_high()`/`swing_low()`),
    lo que podía producir resultados distintos a los de una estrategia real
    (ver el plan). Ahora recibe el output de esas MISMAS 2 funciones ya
    separado -- el sub_kind se decide por CUÁL función lo produjo, no por
    una columna `swing_type` (que `swing_high()`/`swing_low()` no tienen)."""
    elements = []
    for time, row in swing_high.iterrows():
        elements.append(_marker(time, row["high"], "swing-high"))
    for time, row in swing_low.iterrows():
        elements.append(_marker(time, row["low"], "swing-low"))
    return elements


def convert_bos_choch(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        sub_kind = "bos" if row["structure_type"] == "BOS" else "choch"
        elements.append(_line(time, row["close"], row["close_time"], row["close"], sub_kind))
    return elements


def convert_liquidity_sweep(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        elements.append(_line(time, row["swept_level"], row["close_time"], row["swept_level"], "liquidity-sweep"))
    return elements


def convert_order_blocks(bullish: pd.DataFrame, bearish: pd.DataFrame) -> list[dict]:
    """Antes recibía el DataFrame COMBINADO de `df.smc.order_blocks()` --
    distinto de las funciones ATÓMICAS que usan los executors del workflow
    (`BullishOrderBlockExecutor`/`BearishOrderBlockExecutor`:
    `bullish_order_block()`/`bearish_order_block()`), mismo problema que
    `convert_swings` arriba. Ninguna de las 2 funciones atómicas tiene
    columna `direction` (es implícita por cuál se llamó)."""
    elements = []
    for time, row in bullish.iterrows():
        elements.append(_box(time, row["top"], row["close_time"], row["bottom"], "bullish-ob", direction=1))
    for time, row in bearish.iterrows():
        elements.append(_box(time, row["top"], row["close_time"], row["bottom"], "bearish-ob", direction=-1))
    return elements


def convert_fair_value_gaps(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        sub_kind = "bullish-fvg" if row["direction"] == 1 else "bearish-fvg"
        elements.append(
            _box(time, row["top"], row["close_time"], row["bottom"], sub_kind, direction=row["direction"], filled=row["filled"])
        )
    return elements


def convert_fractal(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        sub_kind = "bullish-fractal" if row["direction"] == 1 else "bearish-fractal"
        elements.append(_box(time, row["top"], row["confirm_time"], row["bottom"], sub_kind, direction=row["direction"]))
    return elements


def convert_divergence(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        elements.append(
            _line(
                row["prior_time"], row["prior_price"], time, row["price"],
                row["divergence_type"].replace("_", "-"), direction=row["direction"],
            )
        )
    return elements


def convert_ema(df: pd.DataFrame) -> list[dict]:
    return [_multiline_element(df, [("ema", "EMA", "ema")])]


def convert_rsi(df: pd.DataFrame) -> list[dict]:
    return [_multiline_element(df, [("rsi", "RSI", "rsi")])]


def convert_atr(df: pd.DataFrame) -> list[dict]:
    return [_multiline_element(df, [("atr", "ATR", "atr")])]


def convert_equal_levels(records: list[dict], sub_kind: str) -> list[dict]:
    """`records` viene de `df.smc.equal_high(as_records=True)`/`equal_low(...)`
    -- SIN filtro de cercanía al precio (`max_distance_pct`, un filtro de
    PUNTUACIÓN de la estrategia, no de la función de cálculo en sí -- mismo
    criterio que ya usa `indicator_persistence.py` para las EqualLevel que
    dibuja el chart del builder: "en el chart se siguen viendo todos los
    niveles, cerca y lejos")."""
    return [_line(r["first_time"], r["price"], r["second_time"], r["price"], sub_kind) for r in records]


def convert_swing_classification(df: pd.DataFrame, sub_kind: str, price_col: str) -> list[dict]:
    """HH/LH usan `price_col="high"` (vienen de `swing_high()`); HL/LL usan
    `price_col="low"` (vienen de `swing_low()`) -- mismas 2 columnas que
    `convert_swings` ya lee, la única diferencia real es el filtro de
    clasificación ya aplicado aguas arriba (ver `views.py`)."""
    return [_marker(time, row[price_col], sub_kind) for time, row in df.iterrows()]


def convert_expansion(df: pd.DataFrame) -> list[dict]:
    """Una vela por fila -- se marca en su `high`, mismo criterio visual que
    un swing-high (referencia arriba del cuerpo de la vela)."""
    return [_marker(time, row["high"], "expansion") for time, row in df.iterrows()]


def convert_consolidation(full_df: pd.DataFrame, consolidated: pd.DataFrame) -> list[dict]:
    """`consolidated` trae SOLO las velas que califican -- filas no
    necesariamente contiguas entre sí en tiempo. Se agrupan corridas
    consecutivas (misma corrida = posiciones consecutivas en `full_df`, el
    DataFrame ORIGINAL sin filtrar) en una sola caja por corrida (zona), no
    una caja por vela -- necesita `full_df` para saber qué filas de
    `consolidated` eran realmente adyacentes antes del filtro."""
    if consolidated.empty:
        return []
    positions = full_df.index.get_indexer(consolidated.index)
    elements = []
    start = 0
    for i in range(1, len(positions) + 1):
        if i == len(positions) or positions[i] != positions[i - 1] + 1:
            group = consolidated.iloc[start:i]
            elements.append(
                _box(
                    group.index[0], group["high"].max(),
                    group.index[-1], group["low"].min(),
                    "consolidation", direction=0,
                )
            )
            start = i
    return elements


def convert_demand_zone(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        elements.append(
            _box(time, row["top"], row["close_time"], row["bottom"], "demand-zone", direction=row["direction"])
        )
    return elements


def convert_bb50(df: pd.DataFrame) -> list[dict]:
    return [_multiline_element(df, [("lower", "Lower", "lower"), ("middle", "Base", "middle"), ("upper", "Upper", "upper")])]


def convert_stochastic_oscillator(df: pd.DataFrame) -> list[dict]:
    extra = {"upper_trigger": _num(df["upper_trigger"].iloc[0]), "lower_trigger": _num(df["lower_trigger"].iloc[0])}
    return [_multiline_element(df, [("slowK", "Slow K", "slow_k"), ("fastD", "Fast D", "fast_d")], extra=extra)]


def elements_response(elements: list[dict], indicator_id: str | None = None) -> dict:
    if indicator_id:
        for element in elements:
            anchor = element.get("time", element.get("time1"))
            element["id"] = f"{indicator_id}:{element['sub_kind']}:{anchor}"
    return {"elements": elements}
