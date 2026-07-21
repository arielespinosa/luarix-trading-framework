# Referencia: `.smc`

`SMCAccessor` — Smart Money Concepts. 13 métodos públicos. Todos los ejemplos de esta página usan el mismo DataFrame sintético, determinístico y ya validado por la suite de tests (`pandas_luarix/test_pandas_luarix.py::synthetic_ohlc`): un zigzag senoidal de 260 velas con 4 anomalías construidas a propósito — un FVG alcista en las barras 100-102 (rellenado en la 110), un par de altos iguales en las barras 30/150, y un swing low aislado en la barra 60 barrido en la 70.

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
df.loc[100, ["open", "close", "high", "low"]] = [90.0, 90.5, 90.6, 89.9]
df.loc[101, ["open", "close", "high", "low"]] = [91.0, 92.0, 92.2, 90.9]
df.loc[102, ["open", "close", "high", "low"]] = [95.0, 96.0, 96.2, 94.8]
df.loc[110, ["open", "close", "high", "low"]] = [92.0, 90.0, 92.5, 89.0]
df.loc[30, ["open", "close", "high", "low"]] = [129.0, 129.5, 130.00, 128.8]
df.loc[150, ["open", "close", "high", "low"]] = [129.0, 129.6, 130.02, 128.9]
for i in range(56, 70):
    df.loc[i, ["open", "close", "high", "low"]] = [95.0, 95.2, 95.5, 94.5]
df.loc[60, ["open", "close", "high", "low"]] = [95.0, 95.2, 95.5, 80.0]
df.loc[70, ["open", "close", "high", "low"]] = [91.0, 90.0, 91.2, 79.0]
```

---

## `swings` / `swing_high` / `swing_low`

```python
def swings(self, length: int = 50) -> pd.DataFrame
def swing_high(self, length: int = 50, include_mitigated: bool = False) -> pd.DataFrame
def swing_low(self, length: int = 50, include_mitigated: bool = False) -> pd.DataFrame
```

`swings` devuelve altos y bajos confirmados juntos (columna `swing_type`); `swing_high`/`swing_low` los devuelven por separado, con una columna `mitigated` (`True` una vez que el precio cierra más allá del nivel).

| Parámetro | Tipo | Default | Qué hace |
|---|---|---|---|
| `length` | `int` | `50` | Barras de confirmación del pivote — ver [el aviso sobre lag](architecture.md#el-concepto-mas-importante-posicion-entera-vs-indice-real) |
| `include_mitigated` (solo `swing_high`/`swing_low`) | `bool` | `False` | Si se incluyen los niveles ya mitigados |

**Columnas de retorno**: todas las columnas OHLC originales + `swing_type` (`"high"`/`"low"`, solo en `swings`) o `mitigated` (`bool`, solo en `swing_high`/`swing_low`).

```python
sh = df.smc.swing_high(length=5, include_mitigated=True)
sl = df.smc.swing_low(length=5, include_mitigated=True)
```
```text
           high  mitigated
225  115.159234      False
246  115.178381      False
```
(dos últimas filas de `swing_high` — 13 pivotes altos detectados en total sobre las 260 barras)

::: pandas_luarix.smc.accessor.SMCAccessor.swings
::: pandas_luarix.smc.accessor.SMCAccessor.swing_high
::: pandas_luarix.smc.accessor.SMCAccessor.swing_low

---

## `equal_high` / `equal_low` / `equal_high_low`

```python
def equal_high(self, length=3, method=EqualLevelMethod.ATR_PIVOT, equal_threshold=0.1,
                atr_period=200, tolerance_pct=0.003, include_mitigated=False,
                as_records=False) -> list[pd.DataFrame] | list[dict]
def equal_low(self, ...) -> list[pd.DataFrame] | list[dict]   # firma simétrica
def equal_high_low(self, ...) -> tuple[list[pd.DataFrame], list[pd.DataFrame]]
```

!!! warning "`length` por defecto es 3 acá, no 50 como en el resto de `.smc`"
    Es la única inconsistencia de default en todo el accessor — no está documentada ni justificada en el código. Si venís de usar `swing_high(length=50)` y llamás `equal_high()` sin pasar `length=`, vas a obtener un lookback mucho más corto sin darte cuenta. Ver [Known Issues #4](known-issues.md#4-length-igual-a-3-por-defecto-en-equal_high-equal_low-y-equal_high_low).

Devuelve **una lista de DataFrames**, no un único DataFrame — cada elemento de la lista es un grupo de 2+ velas con un nivel prácticamente igual (según `method`: `EqualLevelMethod.ATR_PIVOT` compara pivotes consecutivos con tolerancia escalada por ATR; `EqualLevelMethod.PCT_RANGE` agrupa por cercanía porcentual). `as_records=True` devuelve en cambio una lista de `dict` con `first_index, second_index, price, bullish, first_time, second_time, c1, c2`.

`equal_high_low` no tiene docstring en el código — ver [Known Issues #2](known-issues.md#2-equal_high_low-sin-docstring). Devuelve la tupla `(grupos_de_altos, grupos_de_bajos)`, y — a diferencia de los otros dos — no acepta `as_records`.

```python
groups = df.smc.equal_high(method="pct_range", tolerance_pct=0.003, include_mitigated=True)
match = [g for g in groups if set(g.index) == {30, 150}][0]
```
```text
       high  mitigated
30   130.00      False
150  130.02      False
```
(el par de altos iguales construido a propósito en las barras 30 y 150 — diferencia de 0.02, dentro de la tolerancia del 0.3%)

::: pandas_luarix.smc.accessor.SMCAccessor.equal_high
::: pandas_luarix.smc.accessor.SMCAccessor.equal_low
::: pandas_luarix.smc.accessor.SMCAccessor.equal_high_low

---

## `bos_choch`

```python
def bos_choch(self, length: int = 50, confluence_filter: bool = False, as_records: bool = False) -> pd.DataFrame | list[dict]
```

Break of Structure / Change of Character. Fila en la barra donde rompe cada evento, columnas `structure_type` (`"BOS"`/`"CHOCH"`) y `direction` (`1` alcista / `-1` bajista).

```python
events = df.smc.bos_choch(length=5)
```
```text
    structure_type  direction
81             BOS          1
150            BOS          1
155          CHOCH         -1
```

::: pandas_luarix.smc.accessor.SMCAccessor.bos_choch

---

## `bullish_order_block` / `bearish_order_block` / `order_blocks`

```python
def bullish_order_block(self, length=50, ob_mitigation=ObMitigation.HIGH_LOW, atr_period=200,
                         high_vol_multiplier=2.0, volatility_method=VolatilityMethod.ATR,
                         confluence_filter=False, include_mitigated=False) -> pd.DataFrame
def bearish_order_block(self, ...) -> pd.DataFrame   # firma simétrica
def order_blocks(self, ..., as_records: bool = False) -> pd.DataFrame | list[dict]
```

`order_blocks` es la unión de `bullish_order_block` + `bearish_order_block`, con una columna `direction` agregada (`1`/`-1`) para poder filtrar sin llamar a los dos métodos por separado.

| Parámetro | Qué hace |
|---|---|
| `ob_mitigation` | `ObMitigation.HIGH_LOW` (mitigado cuando el precio toca el rango top/bottom) o `.CLOSE` (mitigado solo cuando el *cierre* lo cruza) — ver [Enums](enums.md) |
| `volatility_method` | Qué ATR interno usa para decidir qué vela cuenta como "alta volatilidad" al construir el bloque — ver la advertencia sobre las [dos implementaciones de ATR](known-issues.md#6-dos-implementaciones-de-atr-que-no-son-intercambiables) |

```python
obs = df.smc.order_blocks(length=5, include_mitigated=True)
```
```text
            top      bottom  direction  mitigated
76    85.799173   84.899322          1       True
136   85.813805   85.000135          1       True
150  130.020000  128.900000         -1      False
```

::: pandas_luarix.smc.accessor.SMCAccessor.bullish_order_block
::: pandas_luarix.smc.accessor.SMCAccessor.bearish_order_block
::: pandas_luarix.smc.accessor.SMCAccessor.order_blocks

---

## `liquidity_sweep`

```python
def liquidity_sweep(self, length=50, levels=LiquidityLevels.SWINGS, method=EqualLevelMethod.ATR_PIVOT,
                     equal_threshold=0.1, atr_period=200, tolerance_pct=0.003,
                     max_confirmation_bars=50) -> pd.DataFrame
```

Detecta una mecha que perfora un nivel (swing o equal-high/low, según `levels`) y cuyo cierre vuelve adentro dentro de `max_confirmation_bars` — un stop hunt / barrida de liquidez. Fila en la barra que barre, columnas `swept_level`, `swept_level_type` (`"swing_high"`/`"swing_low"`/`"equal_high"`/`"equal_low"`), `direction`.

```python
sweeps = df.smc.liquidity_sweep(length=5, levels="swings", max_confirmation_bars=15)
```
```text
    high   low  close  swept_level swept_level_type  direction
70  91.2  79.0   90.0         80.0        swing_low          1
```
(el swing low en 80.0 construido en la barra 60, barrido en la 70 — mecha hasta 79.0, cierre vuelve a 90.0)

!!! warning "Forma del resultado vacío inconsistente con otros métodos"
    Si no hay ningún sweep, devuelve `pd.DataFrame(columns=["swept_level", "swept_level_type", "direction"])` — sin las columnas OHLC ni el tipo de índice original del `df`. Otros métodos (ej. `fair_value_gaps`) sí preservan la forma completa en su caso vacío. Ver [Known Issues #8](known-issues.md#8-formas-de-resultado-vacio-inconsistentes).

::: pandas_luarix.smc.accessor.SMCAccessor.liquidity_sweep

---

## `fair_value_gaps`

```python
def fair_value_gaps(self, min_gap_atr_multiple: float = 0.0, atr_period: int = 200,
                     include_filled: bool = False, as_records: bool = False) -> pd.DataFrame | list[dict]
```

Gap clásico de 3 velas. Fila en la vela de confirmación (la 3ª), columnas `top`, `bottom`, `direction`, `filled`.

```python
fvgs = df.smc.fair_value_gaps(include_filled=True)
```
```text
      top  bottom  direction  filled
102  94.8    90.6          1    True
```
(el FVG alcista construido en 100-102, marcado `filled=True` porque la barra 110 lo rellenó)

::: pandas_luarix.smc.accessor.SMCAccessor.fair_value_gaps

---

## `fib_expansion`

```python
def fib_expansion(self, length: int = 50, ratios: tuple[float, ...] = (1.272, 1.414, 1.618)) -> pd.DataFrame
```

Proyecta objetivos de take-profit a partir de patrones A-B-C de swings consecutivos alternados (low→high→low o high→low→high). Es el único método de `.smc` cuyas filas **no** son un subconjunto de `df` — cada fila es un evento derivado (una combinación patrón×ratio), con `a_time`/`b_time`/`c_time` agregados por el accessor a partir del índice real.

```python
exp = df.smc.fib_expansion(length=10)
```
```text
       a_price    b_price     c_price  ratio    d_price  direction
57  115.159234  84.833881  115.178381  1.272  76.604533         -1
58  115.159234  84.833881  115.178381  1.414  72.298332         -1
59  115.159234  84.833881  115.178381  1.618  66.111960         -1
```
(un mismo patrón A-B-C genera 3 filas, una por cada ratio en `ratios`)

::: pandas_luarix.smc.accessor.SMCAccessor.fib_expansion

---

## `fractal`

```python
def fractal(self, length: int = 5, include_mitigated: bool = False) -> pd.DataFrame
```

Fractales (swing highs/lows) representados como caja: `top`/`bottom` = high/low de la vela de origen, horizontal hasta `confirm_time`. Pensado como base para fractales estilo IPDA sin romper este contrato.

!!! warning "Convención de signo de `direction` invertida respecto a `bos_choch`/`order_blocks`"
    Acá `direction=1` significa "fractal alcista, sobre un swing **low** — soporte" (describe el *tipo de nivel*, no una ruptura). En `bos_choch`/`order_blocks`, `direction=1` significa "rompió hacia arriba" (una *dirección de ruptura*). Ambos son consistentes puertas adentro, pero es fácil confundirlos leyendo por encima. Ver [Known Issues #5](known-issues.md#5-convencion-de-signo-de-direction-invertida-en-fractal).

```python
fr = df.smc.fractal(length=5)
```
```text
            top      bottom  confirm_time  direction  mitigated
225  115.159234  114.196547           230         -1      False
235   85.905212   84.833881           240          1      False
246  115.178381  114.126062           251         -1      False
```

::: pandas_luarix.smc.accessor.SMCAccessor.fractal
