# Known Issues

Esta página consolida **hallazgos reales y verificados** al documentar `pandas_luarix` — no suposiciones. Cada uno se confirmó leyendo el código fuente real (no solo el docstring). El objetivo es que el equipo los tenga presentes y decida, con contexto completo, cuáles vale la pena corregir y en qué orden. Nada de esto se corrigió como parte de este trabajo de documentación — documentar la realidad tal cual está era el objetivo explícito.

## 1. Docstrings mezclan español e inglés sin criterio

La mayoría de los docstrings están en inglés (`liquidity_sweep`, `fair_value_gaps`, `swings`, `bos_choch`, los métodos de order blocks, todo `AnalysisAccessor.divergence`), pero varios están en español (`fib_expansion`, `fractal`, y las 3 clases de accessor — la de `SMCAccessor` está en inglés, pero las de `IndicatorsAccessor`/`AnalysisAccessor` están en español). Si en algún momento se usa `mkdocstrings` para generar referencia adicional directamente desde el código, el resultado va a mostrar los dos idiomas mezclados en la misma página sin ningún criterio aparente.

**Sugerencia**: elegir un idioma (inglés parece el más usado hoy) y normalizar en una pasada dedicada.

## 2. equal_high_low sin docstring

`SMCAccessor.equal_high_low` es el único método público de los 18 en los 3 accessors que no tiene ningún docstring. Tampoco acepta `as_records` (a diferencia de `equal_high`/`equal_low`, de los que se compone) — otra inconsistencia menor de API.

## 3. Los constructores no documentan el contrato de columnas OHLC

Ninguno de los 3 `__init__` de los accessors (`SMCAccessor`, `IndicatorsAccessor`, `AnalysisAccessor`) tiene docstring propio, pese a que los 3 llaman a `validate_ohlc_columns(df)` — el contrato real ("tu DataFrame necesita columnas `open`/`high`/`low`/`close`, si no vas a obtener un `ValueError`") no está documentado en ningún lado del código, solo se puede inferir leyendo `_core/validation.py`.

## 4. length igual a 3 por defecto en equal_high, equal_low y equal_high_low

Ver también la advertencia en [Referencia .smc](smc-accessor.md#equal_high-equal_low-equal_high_low). Todo el resto de `.smc` usa `length=50` por defecto — `equal_high`/`equal_low`/`equal_high_low` son la única excepción, con `length=3`. No hay ningún comentario en el código que explique la razón. Un desarrollador que migra de `swing_high(length=50)` a `equal_high()` sin pasar `length=` explícito va a obtener resultados con un lookback mucho más corto, silenciosamente.

**Sugerencia**: si no hay una razón real para el default distinto, unificar a `length=50` como el resto del accessor (rompería compatibilidad con quien ya dependa del `3` implícito — evaluar con el equipo antes de cambiarlo).

## 5. Convención de signo de direction invertida en fractal

En `bos_choch` y `order_blocks`, `direction=1` significa "rompió/formó hacia arriba" (una dirección de ruptura). En `fractal`, `direction=1` significa "fractal alcista, formado sobre un swing low — nivel de soporte" (describe qué tipo de nivel es, no una ruptura). Los dos son internamente consistentes y están bien documentados en su propio método, pero es fácil asumir que "direction=1" significa lo mismo en todos lados si se lee la referencia por encima.

**Sugerencia**: al menos dejar una nota cruzada en ambos docstrings señalando la diferencia — ya está hecho en esta documentación ([`.smc` → fractal](smc-accessor.md#fractal)), pero no en el código fuente.

## 6. Dos implementaciones de ATR que no son intercambiables

`IndicatorsAccessor.atr()` delega en `pandas_ta_classic.atr(...)`. Todo el ATR interno de `.smc` (tolerancia de equal-levels, filtro de tamaño de FVG, detección de vela de alta volatilidad para order blocks) pasa en cambio por `_core/volatility.py::compute_atr` — Wilder, **sembrado con la SMA** de los primeros `period` true ranges antes de empezar el suavizado recursivo, a propósito, para bit-matchear un indicador de referencia externo. El propio docstring de `compute_atr` advierte: *"a naive `.ewm(adjust=False)` from bar 0 diverges from this by ~10% for hundreds of bars"*.

Esto significa que `df.indicators.atr(length=200)["atr"]` y el ATR que `df.smc.order_blocks(atr_period=200)` usa por dentro **no son el mismo número** — ya fue la causa real de un bug (el propio test `test_equal_high_low_matches_reference_smc_indicator` existe para evitar que se repita).

**Sugerencia**: si algún día se decide unificar en una sola implementación, hay que decidir primero cuál de las dos es la "correcta" para cada caso de uso — no es solo un refactor cosmético, cambiaría valores calculados que estrategias reales podrían estar consumiendo.

## 7. stochastic_oscillator no usa pandas_ta_classic

`IndicatorsAccessor.stochastic_oscillator` es el único de los 5 métodos de `.indicators` que no llama a `pandas_ta_classic` (`ta`) — está implementado a mano con `.rolling()`, pese a que el módulo importa `ta` y lo usa en `bb50`/`ema`/`rsi`/`atr`. No hay evidencia de que sea un bug (el resultado se ve razonable), pero es una asimetría real que vale la pena entender antes de tocar ese método — capaz `ta.stoch` no daba el mismo resultado que se necesitaba, o simplemente no se migró.

## 8. Formas de resultado vacío inconsistentes

Cuando un método no encuentra nada, la forma del `DataFrame` vacío que devuelve no es uniforme:

- `fair_value_gaps` en su rama vacía re-agrega explícitamente las columnas `top`/`bottom`/`direction`/`filled` tipadas sobre `df.iloc[0:0]` — preserva las columnas OHLC y el tipo de índice original.
- `liquidity_sweep` en cambio cae a `pd.DataFrame(columns=["swept_level", "swept_level_type", "direction"])` — sin columnas OHLC, con un `RangeIndex` por defecto en vez del índice real del `df`.

Código que hace `.columns` o asume el dtype del índice sobre un resultado vacío necesita tratar cada método por separado. No hay una convención documentada de "qué forma tiene un resultado vacío" a nivel de paquete.

**Sugerencia**: definir y documentar una convención única (lo más simple: todo resultado vacío preserva columnas + tipo de índice, como ya hace `fair_value_gaps`) y alinear los demás métodos a ella.

## 9. ema menciona vocabulario interno ajeno al paquete

El docstring de `IndicatorsAccessor.ema` dice: *"`source` es la columna OHLC de entrada (catálogo NodeDefinition 'ema' expone close/open/high/low)"* — "catálogo NodeDefinition" es terminología de un sistema completamente distinto dentro del monorepo (el constructor visual de nodos del backend), sin relación con la API pública de `pandas_luarix`. Cualquiera leyendo la documentación de este paquete de forma aislada no va a entender esa referencia.

**Sugerencia**: reescribir sin la mención a "NodeDefinition" — este sitio ya lo hace en la [referencia de `.indicators`](indicators-accessor.md#ema).

## 10. tests es un scaffold huérfano, no infraestructura de test

`pandas_luarix/tests/__init__.py` + `pandas_luarix/tests/builders.py` existen como subpaquete, pero **no** son donde vive la suite real (`pandas_luarix/test_pandas_luarix.py`, fuera de `tests/`, no importa nada de ahí). `tests/__init__.py` reexporta un subconjunto de los mismos nombres que ya reexporta la raíz del paquete (omite `IndicatorsAccessor`, `AnalysisAccessor`, `fib_expansion`), y `tests/builders.py` menciona en sus comentarios una "Fase 3.1" y tests `xfail(strict=True)` que no existen en el archivo de tests actual — todo apunta a que es un scaffold de un refactor anterior que quedó sin terminar de limpiar.

**Sugerencia**: antes de borrarlo, confirmar con quien lo escribió si hay algo ahí que todavía haga falta rescatar — no se asumió unilateralmente en este trabajo de documentación que sea seguro eliminarlo.

## 11. Packaging mínimo: falta pytest como dependencia y metadata de publicación

`pandas_luarix/pyproject.toml` declara solo 3 dependencias de runtime (`pandas`, `numpy`, `pandas_ta_classic`) — correcto para el paquete en sí, pero no declara `pytest` en ningún extra (`[project.optional-dependencies]` ni siquiera existe), pese a que los tests lo necesitan. Tampoco tiene `license`, `authors`, `classifiers`, ni `[project.urls]` — packaging mínimo viable para uso interno dentro del monorepo, pero insuficiente si algún día se decide publicar el paquete de forma standalone (ej. a un índice privado de PyPI).

**Sugerencia**: agregar un extra `[project.optional-dependencies] test = ["pytest"]` como mínimo, y completar la metadata de publicación cuando/si se decida publicar el paquete fuera del monorepo.
