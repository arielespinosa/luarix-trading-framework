# Pandas Luarix

`pandas_luarix` es una librería de análisis técnico para trading, implementada como **accessors de pandas** — es decir, se usa como si fuera parte de `pandas` mismo (`df.smc.order_blocks()`, `df.indicators.rsi()`), no como funciones sueltas que hay que importar una por una.

Cubre dos familias de análisis:

- **Smart Money Concepts (SMC)** — swings, order blocks, fair value gaps, liquidity sweeps, equal highs/lows, BOS/CHoCH, fractales, expansión de Fibonacci. Todo bajo el accessor `.smc`.
- **Indicadores clásicos** — Bollinger Bands, EMA, RSI, ATR, Stochastic Oscillator. Bajo el accessor `.indicators`.
- Más una herramienta genérica de **detección de divergencias**, reusable con cualquier oscilador (no solo los de este paquete), bajo `.analysis`.

!!! tip "Por qué existe este paquete"
    El equipo tenía un port bar-a-bar (estilo Pine Script) de SMC en `app/tradingview/smc_indicator.py`, fiel al indicador original de LuxAlgo pero lento y difícil de extender. `pandas_luarix` es una reimplementación **vectorizada** de los mismos conceptos — confirmado ~1.4x más rápido en benchmarks reales, y mucho más fácil de testear e incorporar a nuevas estrategias. El port original **no se eliminó**: se mantiene deliberadamente como "oráculo" de referencia para verificar que esta reimplementación calcula los mismos eventos — ver [Testing](testing.md).

## Instalación

Dentro del monorepo, el paquete ya está instalado en modo editable en el entorno virtual del proyecto:

```bash
cd nexora-trading-framework
pip install -e ./pandas_luarix
```

Dependencias reales (`pandas_luarix/pyproject.toml`): `pandas>=3.0`, `numpy>=2.4`, `pandas_ta_classic>=0.5.44`. Requiere Python ≥3.11. El paquete se llama `pandas-luarix` (con guion) en metadata de distribución, pero se importa como `pandas_luarix` (con guion bajo) — es la convención estándar, pero vale aclararla para quien nunca lo vio.

## Quick start

Los accessors se registran con un simple `import pandas_luarix` — no hace falta llamar a ninguna función de inicialización:

```python
import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401 — el import registra los accessors .smc/.indicators/.analysis

# Cualquier DataFrame con columnas OHLC (open, high, low, close) sirve.
# El índice puede ser DatetimeIndex, RangeIndex, o lo que sea — ver Arquitectura.
np.random.seed(7)
n = 260
t = np.linspace(0, 8 * np.pi, n)
close = 100 + 10 * np.sin(t) + np.random.normal(0, 0.5, n)
high = close + np.random.uniform(0.2, 1.5, n)
low = close - np.random.uniform(0.2, 1.5, n)
open_ = close + np.random.normal(0, 0.3, n)
volume = np.random.uniform(100, 1000, n)

df = pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume})

swings = df.smc.swings(length=10)
print(swings.head(3))
```

Salida real (verificada corriendo el ejemplo, no inventada):

```text
          open        high         low       close      volume swing_type
1   100.288427  101.898841   99.865862  100.735885  941.510886        low
16  110.084647  111.525759  110.019413  110.275635  106.144855       high
45   90.339336   90.358952   88.416358   89.690054  705.804961        low
```

Notá que el resultado es un **subconjunto de filas del propio `df`** (mismas columnas OHLC, mismo índice), con una columna agregada (`swing_type`). Este patrón — "el resultado son filas reales de tu DataFrame, más columnas nuevas" — es la convención que siguen casi todos los métodos de `.smc`, explicada en detalle en [Arquitectura](architecture.md).

## Próximos pasos

- **[Arquitectura](architecture.md)** — el patrón de accessor, el límite público/privado con `_core/`, y el concepto de índice posicional-vs-real que hace falta entender antes de leer cualquier referencia de método.
- **[Referencia `.smc`](smc-accessor.md)**, **[`.indicators`](indicators-accessor.md)**, **[`.analysis`](analysis-accessor.md)** — cada método público con firma, parámetros, columnas de retorno y ejemplo ejecutable.
- **[Known Issues](known-issues.md)** — inconsistencias y deuda técnica real detectadas al documentar este paquete, para que el equipo las tenga presentes (y las priorice si corresponde).
