"""Cálculo de tamaño de posición. Extraído de `app/strategy_conditions.py`
(archivado en `app/_legacy/`) -- es la única función de ese módulo con un
importador real fuera del backtester Python legacy: la usa
`workflows/execution/nodes/execution.py` (motor Django real) para todo cálculo
de cantidad de orden."""


def calc_quantity(price: float, capital: float, percent: float):
    if not 0 < percent < 1:
        raise ValueError("Percent must be between (0, 1)")
    raw = (capital * percent) / price
    if price >= 10000:
        return round(raw, 4)
    elif price >= 1000:
        return round(raw, 3)
    return round(raw, 2)
