# Referencia: `.indicators`

`IndicatorsAccessor` — indicadores técnicos clásicos (no-SMC). 5 métodos públicos. A diferencia de `.smc`, la mayoría de estos métodos delega directo en [`pandas_ta_classic`](https://pypi.org/project/pandas_ta_classic/) en vez de en `_core/` — ver la nota en [Arquitectura](architecture.md) sobre por qué este accessor es la excepción.

Todos los ejemplos usan el mismo generador base que [`.smc`](smc-accessor.md) pero **sin** las anomalías engineered (no hacen falta para indicadores clásicos):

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
```

!!! note "Todos devuelven el DataFrame completo, no un subconjunto de filas"
    A diferencia de casi todo `.smc`, los métodos de `.indicators` devuelven **todas** las filas de `df` (una copia, con columnas nuevas agregadas) — tiene sentido porque un indicador como RSI o ATR tiene un valor en cada vela, no solo en eventos puntuales.

---

## `bb50`

```python
def bb50(self, length: int = 50, std: float = 2.0) -> pd.DataFrame
```

Bollinger Bands sobre el cierre. Agrega `lower`, `middle`, `upper`.

```python
bb = df.indicators.bb50(length=20, std=2.0)
```
```text
         close      lower     middle       upper
258  91.185621  78.773186  99.979087  121.184988
259  95.362072  78.779742  99.982578  121.185415
```

!!! warning "Extracción posicional de columnas, no por nombre"
    Internamente, `bb50` llama a `pandas_ta_classic.bbands(...)` y toma `bb.iloc[:, 0]` → `lower`, `bb.iloc[:, 1]` → `middle`, `bb.iloc[:, 2]` → `upper` — por **posición**, no por el nombre real que `pandas_ta_classic` le da a esas columnas. Si una futura versión de `pandas_ta_classic` cambia el orden de columnas de `bbands`, esto se rompe en silencio (sin error, solo valores mal etiquetados). No es un bug hoy, pero es frágil — vale la pena tenerlo presente.

::: pandas_luarix.indicators.accessor.IndicatorsAccessor.bb50

---

## `ema`

```python
def ema(self, length: int = 20, source: str = "close") -> pd.DataFrame
```

Media Móvil Exponencial. Agrega `ema`. `source` es la columna OHLC de entrada.

```python
ema = df.indicators.ema(length=20, source="close")
```
```text
         close        ema
258  91.185621  95.475462
259  95.362072  95.464663
```

::: pandas_luarix.indicators.accessor.IndicatorsAccessor.ema

---

## `rsi`

```python
def rsi(self, length: int = 14) -> pd.DataFrame
```

Relative Strength Index sobre el cierre. Agrega `rsi`.

```python
rsi = df.indicators.rsi(length=14)
```
```text
         close        rsi
258  91.185621  42.562967
259  95.362072  48.447803
```

::: pandas_luarix.indicators.accessor.IndicatorsAccessor.rsi

---

## `atr`

```python
def atr(self, length: int = 14) -> pd.DataFrame
```

Average True Range. Agrega `atr`.

```python
atr = df.indicators.atr(length=14)
```
```text
         close       atr
258  91.185621  3.008522
259  95.362072  3.109440
```

!!! danger "No es el mismo ATR que usa `.smc` internamente"
    Este método delega en `pandas_ta_classic.atr(...)`. Todo el ATR que usa `.smc` puertas adentro (tolerancia de equal-levels, filtro de tamaño de FVG, detección de vela de alta volatilidad para order blocks) pasa en cambio por `_core/volatility.py::compute_atr` — una implementación **Wilder, sembrada con SMA** a propósito, para bit-matchear un indicador de referencia externo. **Los dos NO son intercambiables**: `df.indicators.atr(length=200)["atr"]` puede diferir de forma no trivial (~10% en cientos de barras, según el propio docstring de `compute_atr`) del ATR que `df.smc.order_blocks(atr_period=200)` usa por dentro. Este ya fue un bug real corregido antes — ver [Known Issues #6](known-issues.md#6-dos-implementaciones-de-atr-que-no-son-intercambiables). Nunca asumas que podés reproducir a mano el resultado de un método de `.smc` usando `.indicators.atr()`.

::: pandas_luarix.indicators.accessor.IndicatorsAccessor.atr

---

## `stochastic_oscillator`

```python
def stochastic_oscillator(self, length: int = 14, d_length: int = 3,
                           upper_trigger: float = 80.0, lower_trigger: float = 20.0) -> pd.DataFrame
```

Stochastic Oscillator (%K/%D). Agrega `slow_k`, `fast_d`, y los umbrales `upper_trigger`/`lower_trigger` transmitidos como columnas constantes.

```python
stoch = df.indicators.stochastic_oscillator(length=14, d_length=3)
```
```text
         close     slow_k     fast_d  upper_trigger  lower_trigger
258  91.185621  20.937704  11.372747           80.0           20.0
259  95.362072  34.700181  21.886141           80.0           20.0
```

!!! warning "El único método de `.indicators` que NO usa `pandas_ta_classic`"
    Implementado a mano con `.rolling()`, pese a que el módulo importa `pandas_ta_classic` como `ta` y lo usa en los otros 4 métodos de este accessor. No necesariamente un error, pero sí una asimetría real — ver [Known Issues #7](known-issues.md#7-stochastic_oscillator-no-usa-pandas_ta_classic).

::: pandas_luarix.indicators.accessor.IndicatorsAccessor.stochastic_oscillator
