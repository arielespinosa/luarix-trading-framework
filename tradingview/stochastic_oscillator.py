import pandas as pd


def stochastic_oscillator(
    df: pd.DataFrame,
    length: int = 14,
    d_length: int = 3,
    upper_trigger: float = 80.0,
    lower_trigger: float = 20.0,
) -> pd.DataFrame:
    """
    Stochastic Oscillator (port directo del Pine Script v3).

    Pine Script equivalencias:
        lowVal  = lowest(low, length)      → rolling min de low
        highVal = highest(high, length)    → rolling max de high
        slowK   = ((close - lowVal) / (highVal - lowVal)) * 100
        fastD   = sma(slowK, dLength)

    Args:
        df:            DataFrame OHLCV con columnas 'high', 'low', 'close'.
        length:        Ventana del oscilador (default 14).
        d_length:      Ventana del suavizado D (default 3).
        upper_trigger: Nivel de sobrecompra (default 80).
        lower_trigger: Nivel de sobreventa  (default 20).

    Returns:
        DataFrame con columnas:
            slow_k        – línea %K cruda
            fast_d        – línea %D (SMA de slow_k)
            upper_trigger – escalar repetido (sobrecompra)
            lower_trigger – escalar repetido (sobreventa)
    """
    low_val  = df["low"].rolling(length).min()
    high_val = df["high"].rolling(length).max()

    slow_k = ((df["close"] - low_val) / (high_val - low_val)) * 100
    fast_d = slow_k.rolling(d_length).mean()

    return pd.DataFrame({
        "slow_k":        slow_k,
        "fast_d":        fast_d,
        "upper_trigger": upper_trigger,
        "lower_trigger": lower_trigger,
    }, index=df.index)
