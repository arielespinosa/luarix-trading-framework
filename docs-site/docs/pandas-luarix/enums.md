# Enums

Los 4 enums compartidos viven en `pandas_luarix/_core/enums.py` (22 líneas) y se reexportan en la raíz del paquete — `import pandas_luarix; pandas_luarix.EqualLevelMethod.ATR_PIVOT` funciona. Los 4 heredan de `(str, Enum)`, así que también aceptan el valor string directo (`"atr_pivot"` funciona igual que `EqualLevelMethod.ATR_PIVOT`) — cualquier método que reciba uno hace `EnumType(value)` para validar, así que un string mal escrito lanza `ValueError` en vez de fallar en silencio.

!!! note "Ninguno de los 4 tiene docstring propio en el código"
    Las explicaciones de esta página no son un docstring transcripto — se reconstruyeron leyendo el módulo `_core` que realmente implementa cada modo, para documentar el comportamiento real. Ver [Known Issues #3](known-issues.md) sobre la falta de docstrings en general.

## `EqualLevelMethod`

Usado por `equal_high`, `equal_low`, `equal_high_low`, y `liquidity_sweep` (cuando `levels` incluye niveles de equal-high/low).

| Valor | Módulo que lo implementa | Comportamiento real |
|---|---|---|
| `ATR_PIVOT` (default) | `_core/equal_levels.py::detect_equal_levels_atr_pivot` | Compara únicamente **pivotes confirmados** (vía `find_pivots`), y solo contra el pivote **inmediatamente anterior del mismo tipo** (estado persistente de un solo slot — no busca hacia atrás más de un pivote). Tolerancia = `equal_threshold * ATR(atr_period)` en la barra de confirmación — escala con la volatilidad reciente. |
| `PCT_RANGE` | `_core/equal_levels.py::detect_equal_levels_pct_range` | Compara **todas las barras** entre sí (no solo pivotes), agrupando de forma voraz de izquierda a derecha. Un nivel deja de sumar barras al grupo apenas el precio lo supera de forma decisiva (`tolerance_pct` en ambas direcciones). Tolerancia fija en porcentaje, no escala con volatilidad. |

## `ObMitigation`

Usado por `bullish_order_block`, `bearish_order_block`, `order_blocks`.

| Valor | Módulo que lo implementa | Comportamiento real |
|---|---|---|
| `HIGH_LOW` (default) | `_core/order_blocks.py::mitigate_order_blocks` | Mitigado apenas el **high** (bloque bajista) o el **low** (bloque alcista) de una vela posterior toca el rango del bloque — el gatillo más sensible/temprano. |
| `CLOSE` | mismo módulo | Mitigado solo cuando el **cierre** de una vela posterior cruza el rango — más estricto, tarda más en marcar un bloque como mitigado. |

## `VolatilityMethod`

Usado por `bullish_order_block`/`bearish_order_block`/`order_blocks` (para decidir qué vela cuenta como "de alta volatilidad" al construir el bloque, vía `parsed_high_low`).

| Valor | Módulo que lo implementa | Comportamiento real |
|---|---|---|
| `ATR` (default) | `_core/volatility.py::compute_atr` | ATR de Wilder, sembrado con la SMA de los primeros `atr_period` true ranges (no un `.ewm()` frío desde la barra 0) — ver la advertencia sobre las [dos implementaciones de ATR](known-issues.md) que coexisten en el paquete. Ventana fija de `atr_period` barras. |
| `CUMULATIVE_MEAN_RANGE` | `_core/volatility.py::compute_cumulative_mean_range` | Promedio **expansivo** (`.expanding().mean()`) del true range desde la barra 0 — sin ventana fija, sigue incorporando toda la historia para siempre. No usa `atr_period` en absoluto pese a que el parámetro se sigue pasando. |

Con cualquiera de los dos, una vela cuenta como "alta volatilidad" si su rango (`high - low`) es ≥ `high_vol_multiplier * volatilidad` — y en esas velas, `parsed_high_low` **intercambia** high↔low antes de buscar el origen del order block (para no dejar que un solo spike de volatilidad distorsione dónde se ubica el bloque).

## `LiquidityLevels`

Usado únicamente por `liquidity_sweep`, para elegir contra qué tipo de nivel buscar el barrido.

| Valor | Comportamiento real |
|---|---|
| `SWINGS` (default) | Solo barre niveles de `swing_high`/`swing_low` |
| `EQUAL_HIGH_LOW` | Solo barre niveles de `equal_high`/`equal_low` |
| `BOTH` | Ambos tipos de nivel a la vez (unión de los dos escaneos) |

```python
from pandas_luarix import EqualLevelMethod, ObMitigation, VolatilityMethod, LiquidityLevels

print(EqualLevelMethod.ATR_PIVOT)   # EqualLevelMethod.ATR_PIVOT
print(EqualLevelMethod.ATR_PIVOT == "atr_pivot")   # True — son (str, Enum)
```
