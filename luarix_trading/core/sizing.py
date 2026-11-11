"""Cálculo de tamaño de posición. Extraído de `app/strategy_conditions.py`
(archivado en `app/_legacy/`) -- es la única función de ese módulo con un
importador real fuera del backtester Python legacy: la usa
`workflows/execution/nodes/execution.py` (motor Django real) para todo cálculo
de cantidad de orden."""


def _round_quantity(raw: float, price: float, decimals: int | None = None) -> float:
    """Redondea la cantidad al step del exchange. `decimals` (de
    `Broker.quantity_decimals`, el exchange real que se simula) manda cuando
    se pasa -- p.ej. Binance usa 4 decimales (step 0.0001) para ETHUSDT, que
    el heurístico por precio de abajo redondeaba a 2 y divergía de TradingView.

    Sin `decimals` (caller que no lo resuelve, o exchange sin el dato) se cae
    al heurístico histórico por precio: 4 decimales para activos caros
    (≥10000), 3 para medios (≥1000), 2 para el resto. Es una aproximación al
    step real, conservada como fallback para no cambiar el comportamiento de
    ningún caller que todavía no pase `decimals`."""
    if decimals is not None:
        return round(raw, decimals)
    if price >= 10000:
        return round(raw, 4)
    elif price >= 1000:
        return round(raw, 3)
    return round(raw, 2)


def calc_quantity(price: float, capital: float, percent: float, decimals: int | None = None):
    if not 0 < percent < 1:
        raise ValueError("Percent must be between (0, 1)")
    return _round_quantity((capital * percent) / price, price, decimals)


def calc_quantity_fixed(price: float, dollar_amount: float, decimals: int | None = None) -> float:
    """Igual que `calc_quantity`, pero con un monto FIJO en dólares en vez de
    un % del capital -- sin componer con el capital/equity de la cuenta,
    mismo criterio que `strategy.cash`/`order_cash` de TradingView (ver el
    oráculo de paridad `tv_parity/tv_broker.py`: `order_cash / close`, sin
    tope de saldo ni dependencia del capital)."""
    return _round_quantity(dollar_amount / price, price, decimals)
