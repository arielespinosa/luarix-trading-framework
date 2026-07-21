# Arquitectura

## El patrón de accessor de pandas

`pandas_luarix` no exporta funciones sueltas para hacer análisis — engancha 3 clases directamente al objeto `DataFrame` de pandas usando `@pd.api.extensions.register_dataframe_accessor(...)`:

```python
@pd.api.extensions.register_dataframe_accessor("smc")
class SMCAccessor:
    def __init__(self, df: pd.DataFrame):
        validate_ohlc_columns(df)
        self._df = df
```

El efecto de esto: con solo `import pandas_luarix` (nada más — no hace falta llamar ninguna función de setup), **cualquier** `pd.DataFrame` con columnas OHLC gana los namespaces `.smc`, `.indicators` y `.analysis`. Esto es exactamente lo que hace posible escribir `df.smc.order_blocks()` en vez de `pandas_luarix.smc.order_blocks(df)`.

Los 3 accessors registrados:

| Accessor | Clase | Archivo | Qué agrupa |
|---|---|---|---|
| `.smc` | `SMCAccessor` | `pandas_luarix/smc/accessor.py` (606 líneas — el archivo más grande del paquete) | Smart Money Concepts: swings, order blocks, FVGs, liquidity sweeps, equal highs/lows, BOS/CHoCH, fractales, expansión Fibonacci |
| `.indicators` | `IndicatorsAccessor` | `pandas_luarix/indicators/accessor.py` | Indicadores clásicos: Bollinger Bands, EMA, RSI, ATR, Stochastic |
| `.analysis` | `AnalysisAccessor` | `pandas_luarix/analysis/accessor.py` | Herramientas genéricas no atadas a un indicador — hoy solo detección de divergencias |

## Límite público/privado: `_core/`

Ningún accessor implementa su lógica directamente. Cada método público delega en funciones del paquete privado `pandas_luarix/_core/` — 10 módulos, ninguno pensado para importarse desde fuera del paquete (todos empiezan con `_` a nivel de paquete, y `_core/__init__.py` está vacío a propósito: no reexporta nada).

```mermaid
classDiagram
    class SMCAccessor {
        +swings(length) DataFrame
        +swing_high(length, include_mitigated) DataFrame
        +swing_low(length, include_mitigated) DataFrame
        +equal_high(length, method, ...) list~DataFrame~
        +equal_low(length, method, ...) list~DataFrame~
        +bos_choch(length, confluence_filter) DataFrame
        +bullish_order_block(length, ob_mitigation, ...) DataFrame
        +bearish_order_block(length, ob_mitigation, ...) DataFrame
        +order_blocks(length, ...) DataFrame
        +liquidity_sweep(length, levels, ...) DataFrame
        +fair_value_gaps(min_gap_atr_multiple, ...) DataFrame
        +fib_expansion(length, ratios) DataFrame
        +fractal(length, include_mitigated) DataFrame
    }
    class IndicatorsAccessor {
        +bb50(length, std) DataFrame
        +ema(length, source) DataFrame
        +rsi(length) DataFrame
        +atr(length) DataFrame
        +stochastic_oscillator(length, d_length, ...) DataFrame
    }
    class AnalysisAccessor {
        +divergence(indicator, length) DataFrame
    }

    class core_pivots {
        <<_core/pivots.py>>
        find_pivots(high, low, length)
    }
    class core_volatility {
        <<_core/volatility.py>>
        compute_atr(high, low, close, period)
        parsed_high_low(...)
    }
    class core_trend {
        <<_core/trend.py>>
        track_structure_events(...)
    }
    class core_equal_levels {
        <<_core/equal_levels.py>>
        detect_equal_levels_atr_pivot(...)
        detect_equal_levels_pct_range(...)
    }
    class core_order_blocks {
        <<_core/order_blocks.py>>
        build_order_blocks(...)
        mitigate_order_blocks(...)
    }
    class core_liquidity {
        <<_core/liquidity.py>>
        detect_liquidity_sweeps(...)
    }
    class core_fvg {
        <<_core/fair_value_gaps.py>>
        detect_fair_value_gaps(...)
        mark_filled_fvgs(...)
    }
    class core_expansion {
        <<_core/expansion.py>>
        fib_expansion(...)
    }
    class core_divergence {
        <<_core/divergence.py>>
        detect_divergence(...)
    }

    SMCAccessor ..> core_pivots : swings, swing_high/low,\nfib_expansion, bos_choch
    SMCAccessor ..> core_trend : bos_choch, order_blocks
    SMCAccessor ..> core_order_blocks : bullish/bearish/order_blocks
    SMCAccessor ..> core_volatility : order_blocks (parsed_high_low)
    SMCAccessor ..> core_equal_levels : equal_high, equal_low,\nequal_high_low
    SMCAccessor ..> core_liquidity : liquidity_sweep
    SMCAccessor ..> core_fvg : fair_value_gaps
    SMCAccessor ..> core_expansion : fib_expansion

    AnalysisAccessor ..> core_divergence : divergence
    core_divergence ..> core_pivots : pivotea la serie\ndel indicador

    IndicatorsAccessor ..> core_pivots : (ninguno)
```

!!! note "`IndicatorsAccessor` es la excepción arquitectónica"
    A diferencia de `.smc` y `.analysis`, `IndicatorsAccessor` casi no usa `_core/` — llama directo a `pandas_ta_classic` (`bb50`, `ema`, `rsi`, `atr`). La única excepción es `stochastic_oscillator`, implementado a mano con `.rolling()` en vez de `ta.stoch`. Esta asimetría es real (no es un error de este documento) — ver [Known Issues](known-issues.md#7-stochastic_oscillator-no-usa-pandas_ta_classic).

## Capas de dependencia dentro de `_core/`

Los 10 módulos de `_core/` no son independientes entre sí — hay una jerarquía clara, de primitivas de bajo nivel a lógica de más alto nivel:

```mermaid
flowchart TB
    enums["enums.py<br/>(4 enums compartidos)"]
    validation["validation.py<br/>(guardas de entrada)"]
    pivots["pivots.py<br/>find_pivots — el primitivo raíz"]
    volatility["volatility.py<br/>compute_atr, parsed_high_low"]

    trend["trend.py<br/>track_structure_events"]
    equal_levels["equal_levels.py<br/>detect_equal_levels_*"]

    order_blocks["order_blocks.py<br/>build/mitigate_order_blocks"]
    fvg["fair_value_gaps.py<br/>detect/mark_filled_fvgs"]
    expansion["expansion.py<br/>fib_expansion"]
    liquidity["liquidity.py<br/>detect_liquidity_sweeps"]
    divergence["divergence.py<br/>detect_divergence"]

    pivots --> trend
    pivots --> expansion
    pivots --> divergence
    volatility --> equal_levels
    volatility --> order_blocks
    volatility --> fvg
    enums --> equal_levels
    enums --> order_blocks

    trend --> order_blocks

    subgraph accessors["Accessors (capa pública)"]
        smc[".smc"]
        analysis[".analysis"]
    end

    order_blocks --> smc
    fvg --> smc
    expansion --> smc
    liquidity --> smc
    equal_levels --> smc
    trend --> smc
    divergence --> analysis
    validation -.valida entrada.-> smc
    validation -.valida entrada.-> analysis
```

`liquidity.py` es la excepción notable: no depende de ningún otro módulo de `_core/` — recibe tablas de niveles ya construidas (por `pivots`/`equal_levels`, orquestado desde el accessor) y solo escanea hacia adelante buscando el patrón de barrido.

## El concepto más importante: posición entera vs. índice real

Todo el cómputo interno de `_core/` trabaja con **posiciones enteras** (`0, 1, 2, ...`), nunca con el índice real del DataFrame (que puede ser un `DatetimeIndex`, un `RangeIndex`, o cualquier otra cosa). La traducción de "posición entera" a "índice real" pasa **solo una vez**, en el borde del accessor — vía `df.index[posición]` o `df.index.get_indexer(...)`.

Esto es deliberado, no un descuido:

- Permite que el mismo código de `_core/` funcione idéntico sobre datos sintéticos (índice `RangeIndex` en los tests) y sobre velas reales (índice `DatetimeIndex`), sin ninguna rama especial.
- Significa que si alguna vez se llega a importar algo de `_core/` directamente (no está pensado para eso, pero es Python — nada lo impide en tiempo de ejecución), los valores que devuelve **son posiciones, no fechas** — fácil de malinterpretar si no se sabe esto.

!!! warning "`length` no es solo una ventana de suavizado — es una demora de confirmación"
    `find_pivots(high, low, length)` (el primitivo raíz del que dependen swings, equal levels, BOS/CHoCH, order blocks y fractales) confirma un pivote recién `length` barras **después** de que ocurrió — la barra de origen del pivote es `posición_confirmada - length`. Aumentar `length` no solo cambia qué tan significativo tiene que ser un pivote para contar: también aumenta directamente el **lag** entre que el pivote se forma y que queda disponible para el resto del cómputo. Es el modelo mental más importante para interpretar correctamente cualquier parámetro `length` en todo el namespace `.smc`.

## Próximo paso

Con estos dos conceptos (patrón de accessor + posición-vs-índice), la referencia de cada método en [`.smc`](smc-accessor.md), [`.indicators`](indicators-accessor.md) y [`.analysis`](analysis-accessor.md) se lee de corrido sin sorpresas.
