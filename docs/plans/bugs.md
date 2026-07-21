# Bugs / puntos importantes ya analizados

Registro para no tener que re-analizar lo mismo en cada sesión. Ver plan completo en `docs/plans/ipda_fractal_plan.md`.

## ipda_fractal (pandas_luarix) — 2026-07-21

Contexto: revisión de la implementación de `ipda_fractal` (detección de patrones IPDA/ICT
X-1-2-3-4-5 / X-A-B-C) en `pandas_luarix`. El algoritmo en sí (`_core/fractals.py::detect_ipda_expansions`)
está correcto — sus 6 tests pasan al ejecutarlos directamente. Los bugs son de integración:

1. **`pandas_luarix/test_fractals.py:11`** — `from _core.fractals import detect_ipda_expansions`
   (import roto, asume `pandas_luarix/` como root en `sys.path`). Rompe el collection de pytest
   al 100% (0 tests corren). Fix: `from pandas_luarix._core.fractals import detect_ipda_expansions`,
   igual que el resto de `test_pandas_luarix.py`.

2. **`pandas_luarix/smc/accessor.py:609-620` (`_attach_point_times`)** — hardcodea
   `dtype="datetime64[ns]"` (naive) al construir el Series de tiempos por punto. Crashea con
   `TypeError` en cualquier índice tz-aware (el caso real: datos de mercado con
   `datetime64[us, UTC]`). Ya reproducido con datos reales: el notebook
   `notebooks/pandas_luarix_smc.ipynb`, sección 9, tiene guardado exactamente este traceback
   como output de la celda (nunca corrió con éxito). `fractal()` (el método hermano no-IPDA)
   no tiene este problema porque nunca fuerza un dtype, solo indexa `df.index` directamente.

3. **`pandas_luarix/smc/accessor.py:661`** — `print(mode)` suelto dentro de `ipda_fractal`
   (debug leftover, nunca se limpió).

4. **Inconsistencia plural/singular** — el método real es `ipda_fractal` (singular), pero:
   - `accessor.py:664`, el mensaje de `require_min_rows(..., context=f"ipda_fractals(length={length})")`
     dice el plural.
   - `notebooks/pandas_luarix_smc.ipynb` celda `518caf53` llama `df.smc.ipda_fractals()`
     (método que no existe).
   Indica que el método se renombró de plural a singular sin actualizar todos los call sites.

## Punto abierto: posible redundancia de código (sin resolver, pausado 2026-07-21)

Durante la revisión, el usuario señaló que sospechaba código redundante en lo que él mismo
escribió en `_core/fractals.py`, y que en su lugar debería reusarse lo que la librería ya
tiene (via `df.smc.X`). Investigación hecha antes de pausar:

- **Confirmado un caso concreto de duplicación real**: `_core/expansion.py::fib_expansion`
  (código existente, ya testeado) y `_core/fractals.py::_alternating_pivots` (código nuevo)
  reimplementan cada uno, por separado, el mismo paso: fusionar `pivot_high`/`pivot_low` en
  una sola lista ordenada por posición `(pos, price, kind)`. La diferencia es que
  `_alternating_pivots` además colapsa pivotes consecutivos del mismo tipo (reducción estilo
  ZigZag, quedándose con el más extremo) — ese colapso no existe en ningún otro lado del
  código (ni en `fib_expansion`, ni en `swings()`, ni en `divergence.py`), así que esa parte
  **no** es redundante, solo el merge/sort inicial lo es.
  - Propuesta (no confirmada por el usuario todavía): extraer ese merge compartido a una
    función en `_core/pivots.py` (junto a `find_pivots`), usada por `fib_expansion` y por
    `fractals.py`. El colapso ZigZag se queda local a `fractals.py`.

- **Aclaración importante de arquitectura** (para no confundir esto con la sospecha del
  usuario sobre "usar `df.smc.X`"): `_core/fractals.py` NO debe llamar a `df.smc.swings()`
  ni a ningún otro método del accessor. Es intencional: **ningún módulo de `_core/` depende
  del accessor** — `equal_levels.py`, `expansion.py`, `trend.py`, `divergence.py` reciben
  todos `pivot_high`/`pivot_low` (Series) como parámetros, nunca llaman `df.smc.X`. La capa
  `_core` son funciones puras testeables de forma autónoma (así lo dice explícitamente el
  docstring de `test_fractals.py`); `smc/accessor.py` es la única capa que usa `df.smc.X`.
  Si la sospecha de redundancia del usuario apuntaba a "debería llamar a `df.smc.swings()`
  desde `_core`", eso rompería esa capa — hay que aclarar esto antes de implementar.

- **Antes de que se pudiera confirmar cuál de las dos lecturas era la correcta (o si el
  usuario se refería a otra cosa), se pausó la sesión** ("guarda este plan para luego").
  Próxima sesión: retomar con la pregunta de si el caso de `fib_expansion`/`_alternating_pivots`
  es lo que el usuario tenía en mente, antes de tocar código.
