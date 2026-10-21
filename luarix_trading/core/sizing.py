"""Cálculo de tamaño de posición. Extraído de `app/strategy_conditions.py`
(archivado en `app/_legacy/`) -- es la única función de ese módulo con un
importador real fuera del backtester Python legacy: la usa
`workflows/execution/nodes/execution.py` (motor Django real) para todo cálculo
de cantidad de orden."""


def _round_quantity(raw: float, price: float) -> float:
    if price >= 10000:
        return round(raw, 4)
    elif price >= 1000:
        return round(raw, 3)
    return round(raw, 2)


def calc_quantity(price: float, capital: float, percent: float):
    if not 0 < percent < 1:
        raise ValueError("Percent must be between (0, 1)")
    return _round_quantity((capital * percent) / price, price)


def calc_quantity_fixed(price: float, dollar_amount: float) -> float:
    """Igual que `calc_quantity`, pero con un monto FIJO en dólares en vez de
    un % del capital -- sin componer con el capital/equity de la cuenta,
    mismo criterio que `strategy.cash`/`order_cash` de TradingView (ver el
    oráculo de paridad `tv_parity/tv_broker.py`: `order_cash / close`, sin
    tope de saldo ni dependencia del capital)."""
    return _round_quantity(dollar_amount / price, price)
