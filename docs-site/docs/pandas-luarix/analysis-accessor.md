# Referencia: `.analysis`

`AnalysisAccessor` — herramientas de análisis genéricas, no atadas a un indicador concreto. Un solo método público hoy: `divergence`.

## `divergence`

```python
def divergence(self, indicator: pd.Series, length: int = 5) -> pd.DataFrame
```

A diferencia de todo lo demás en `pandas_luarix`, este método **no calcula sobre las columnas OHLC del propio `df`** — recibe cualquier `pd.Series` alineada al mismo índice (RSI, MACD, Volume Oscillator, CVD, Momentum, el `%K` de Stochastic, un indicador propio...) y compara sus pivotes confirmados contra el precio en esas mismas barras, para detectar divergencias regulares/ocultas alcistas/bajistas. Es el único punto de `pandas_luarix` deliberadamente reusable con datos que no vienen de este mismo paquete.

| Parámetro | Tipo | Default | Qué hace |
|---|---|---|---|
| `indicator` | `pd.Series` | — (requerido) | Cualquier serie de oscilador alineada al índice de `df` |
| `length` | `int` | `5` | Barras de confirmación del pivote sobre `indicator` — mismo primitivo `find_pivots` que usa `.smc` |

**Columnas de retorno** (fila = vela del *segundo* pivote de cada evento): `divergence_type` (uno de `"regular_bullish"`, `"hidden_bullish"`, `"regular_bearish"`, `"hidden_bearish"`), `direction` (`1` alcista / `-1` bajista), `price`, `prior_time`, `prior_price`, `indicator_value`, `prior_indicator_value`.

```python
import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401

def _base_ohlc(n=260, seed=7):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    price = 100 + 15 * np.sin(2 * np.pi * t / 20) + rng.normal(0, 0.05, n)
    close = price
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0.05, 0.15, n)
    low = np.minimum(open_, close) - rng.uniform(0.05, 0.15, n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close})

df = _base_ohlc()
rsi = df.indicators.rsi(length=14)["rsi"]
events = df.analysis.divergence(rsi, length=5)
```
```text
     divergence_type  direction       price  prior_price  indicator_value  prior_indicator_value
185  regular_bearish         -1  115.131816   115.070727        67.719664              67.719941
215   hidden_bullish          1   84.938106    84.933155        32.298614              32.314962
```

!!! tip "Se puede usar con cualquier oscilador, no solo con `.indicators`"
    El ejemplo usa `df.indicators.rsi()`, pero `indicator` puede ser una `pd.Series` de cualquier origen — el propio `%K` de `df.indicators.stochastic_oscillator()["slow_k"]`, una serie de Volume Oscillator calculada aparte, o cualquier indicador custom — mientras esté alineada al mismo índice que `df`.

::: pandas_luarix.analysis.accessor.AnalysisAccessor.divergence
