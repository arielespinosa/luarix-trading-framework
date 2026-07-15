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


def convert_swings(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        if row["swing_type"] == "high":
            elements.append(_marker(time, row["high"], "swing-high"))
        else:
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


def convert_order_blocks(df: pd.DataFrame) -> list[dict]:
    elements = []
    for time, row in df.iterrows():
        sub_kind = "bullish-ob" if row["direction"] == 1 else "bearish-ob"
        elements.append(_box(time, row["top"], row["close_time"], row["bottom"], sub_kind, direction=row["direction"]))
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
