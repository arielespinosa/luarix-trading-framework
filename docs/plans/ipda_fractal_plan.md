# Plan: terminar `ipda_fractal` (X-1-2-3-4-5 / X-A-B-C) en pandas_luarix

> Guardado en pausa — no implementado aún. Ver `docs/plans/bugs.md` para el punto abierto
> sobre redundancia de código que quedó sin resolver antes de pausar.

## Contexto

`ipda_fractal` es un intento previo (parcialmente hecho) de portar a `pandas_luarix` un patrón de detección estilo IPDA/ICT que el usuario ya había explorado sin concluir en otro proyecto (`threading-bot`). Ese proyecto anterior quedó abandonado por un problema de sobre-detección ("multi-degree filtering") nunca resuelto, con 4-5 implementaciones de swings/tendencia compitiendo entre sí sin converger — confirmado leyendo su propio PDF de diseño ("Estado actual: Detección funcional, en fase de filtrado y validación") y un archivo literalmente nombrado `mierda.py`.

La implementación actual en `pandas_luarix` (`_core/fractals.py::detect_ipda_expansions`) es, en cambio, **un diseño mucho más simple y ya correcto**: usa un "ruleset híbrido" donde la estructura (HH/HL alcista o LH/LL bajista) es el único filtro duro, y las reglas de Elliott/Fibonacci son solo metadata de confianza (`compliance`), nunca un filtro — evitando exactamente la trampa de sobre-filtrado que hundió el intento anterior. Los 6 tests que ya existen para esta función pasan al ejecutarlos directamente. El problema no es el algoritmo: son bugs de integración puntuales (import roto, bug de timezone, nombre inconsistente) y que el shape de salida no es el que el usuario necesita.

Lo que el usuario pidió explícitamente:
1. **Revisar** la implementación actual (arreglar lo que esté roto).
2. Que el resultado sea un **DataFrame "largo"/tidy: una fila por punto del recorrido** (X, luego 1, luego 2, 3, 4, 5 — o X,A,B,C), no una fila por patrón completo como hoy. Esto **reemplaza** el output actual por defecto (confirmado explícitamente, no se mantiene el formato ancho como default).
3. Que la validación (hoy Fibonacci fijo, hardcodeado) sea **plug-able y parametrizable**: Fibonacci con sus parámetros, ATR con los suyos, o ninguna — la validación es siempre metadata opcional, nunca reemplaza el filtro estructural duro.

No se porta nada del enfoque de `threading-bot` (multi-degree swings, displacement por FVG/body vs ATR con scanning de velas, etc.) — decisión explícita del usuario para mantener el enfoque simple actual. Solo se reutiliza una idea puntual documentada ahí: medir el ATR en la vela de origen (X) del patrón, no en velas posteriores, porque "el propio impulso infla su ATR".

## Bugs encontrados a corregir (parte de la "revisión")

Ver detalle y ubicación exacta en `docs/plans/bugs.md`. Resumen:
1. Import roto en `test_fractals.py` (rompe pytest al 100%).
2. Bug de timezone en `accessor.py::_attach_point_times` (crashea con índices tz-aware, el caso real).
3. `print(mode)` suelto en `accessor.py::ipda_fractal`.
4. Inconsistencia `ipda_fractals` (plural, no existe) vs `ipda_fractal` (real) en el mensaje de error y en el notebook.

## Diseño de la solución

### 1. `pandas_luarix/_core/enums.py`
Agregar (mismo patrón que `EqualLevelMethod`/`ObMitigation`/`VolatilityMethod`):
```python
class IpdaValidationMethod(str, Enum):
    FIBONACCI = "fibonacci"
    ATR = "atr"
    NONE = "none"
```
`IPDA_LABELS` se queda como dict plano (es lookup data, no un parámetro `method=`; no se convierte a Enum).

### 2. `pandas_luarix/_core/fractals.py`

**Scorers Fibonacci** — renombrar `_score_impulse`→`_score_impulse_fibonacci`, `_score_correction`→`_score_correction_fibonacci`, misma lógica, pero las bandas (`_W2_BAND`, `_W3_MIN_EXT`, `_W4_BAND`, `_C_B_BAND`) pasan a ser kwargs con esos valores como default (en vez de constantes de módulo fijas). Fix menor incluido: en `_score_correction_fibonacci`, `rule3_ok`/`rule4_ok` deben ser `None` (no aplica, no hay onda 3/4 en una corrección), no `False` como hoy — importa más ahora que estos valores se van a propagar a cada fila del output tidy.

**Scorers ATR (nuevos)** — `_score_impulse_atr(prices, s, atr_at_x, *, min_atr_mult=1.0)` y `_score_correction_atr(...)`: comparan la magnitud de cada pata impulsiva (`|p1-X|`, `|p3-p2|`, `|p5-p4|` para impulse; `|A-X|`, `|C-B|` para correction) contra `min_atr_mult * atr_at_x`, y `compliance` = fracción de patas que superan el umbral. Si `atr_at_x` es NaN o ≤0 (fuera del warm-up del ATR), devuelven metadata neutra (compliance NaN, rules None) en vez de fallar. Deliberadamente **no** se porta el scanning de cuerpo de vela/FVG del proyecto anterior — solo magnitud de pata vs ATR, que es lo que el usuario pidió como ejemplo concreto.

**`_score_none()`** (nuevo) — devuelve metadata neutra (compliance NaN, rules None) para cuando `validation="none"`.

**`detect_ipda_expansions`** gana: `validation: IpdaValidationMethod | str = "fibonacci"`, `high`/`low` opcionales (solo requeridos si `validation="atr"`, si no se pasan con ATR → `ValueError` explícito), y todos los parámetros de las 3 bandas/umbrales aplanados como kwargs (mismo estilo que `equal_high`). El filtro estructural duro (`_impulse_ok`/`_correction_ok`) sigue corriendo siempre, sin excepción — `validation` solo decide cómo se calcula la metadata de `compliance`, nunca si se emite o no el patrón. El ATR, cuando se usa, se muestrea en `positions[0]` (la vela de origen de X), no en velas posteriores, evitando que el propio impulso infle su ATR. Se agrega columna `validation` al resultado. **El contrato ancho actual (una fila por patrón, columnas `p{i}_pos`/`p{i}_price`) no cambia** — sigue siendo la salida de esta función `_core`, testeable de forma autónoma; el aplanado a "tidy" es una capa aparte (ver siguiente punto), así que los 6 tests actuales seguirán siendo válidos casi sin cambios.

**Nueva función `expansions_to_points(expansions: pd.DataFrame) -> pd.DataFrame`** — el "melt" ancho→largo. Una fila por punto (label X/1/2/3/4/5 o X/A/B/C), columnas:
```
pattern_id, pattern, label, point_index, pos, price,
direction, validation, compliance, rule2_ok, rule3_ok, rule4_ok,
invalidation_level, invalidated
```
`pattern_id` = índice 0..n-1 de patrón (en el orden ya dado por `p0_pos`), permite reagrupar filas de un mismo patrón. No incluye tiempo (eso lo agrega el accessor, que tiene el índice real del df). No incluye `wave2_retrace`/`wave3_ext`/`wave4_retrace`/`n_points`: esos nombres son específicos de Fibonacci y bajo `validation="atr"` significarían otra cosa (múltiplos de ATR) — mantenerlos en el output por defecto sería confuso; quien los necesite en crudo puede llamar `detect_ipda_expansions` directamente (formato ancho, sin cambios). Caso vacío devuelve DataFrame con las mismas columnas, sin filas (mismo patrón que el resto de la librería).

### 3. `pandas_luarix/smc/accessor.py`

- Eliminar `_attach_point_times` completo (bug de tz incluido) — ya no hace falta: el fix es simplemente indexar `df.iloc[points["pos"]]` directamente, igual que ya hace `swings()` (accessor.py:183-196), que nunca tuvo este bug porque nunca reconstruye un `Series` con dtype de fecha hardcodeado.
- **Eliminar el parámetro `as_records`**: con el nuevo default ya "tidy" (una fila por punto, columnas planas), el modo `as_records` (dicts anidados con `points=[...]`) queda redundante — cualquiera que quiera `list[dict]` lo obtiene con `.to_dict("records")`, y quien quiera reagrupar por patrón usa `.groupby("pattern_id")`. Mantener el código de records anidados sería una abstracción sin uso real ya cubierta por el propio shape tidy.
- Nueva firma:
```python
def ipda_fractal(
    self,
    length: int = 50,
    mode: str = "impulse",
    direction: int = 0,
    validation: IpdaValidationMethod = IpdaValidationMethod.FIBONACCI,
    w2_band: tuple[float, float] = (0.382, 0.886),
    w3_min_ext: float = 1.0,
    w4_band: tuple[float, float] = (0.236, 0.618),
    c_b_band: tuple[float, float] = (0.382, 0.886),
    c_min_ext: float = 1.0,
    atr_period: int = 200,
    min_atr_mult: float = 1.0,
) -> pd.DataFrame:
```
Body: valida `mode`/`direction` (igual que hoy, sin el `print(mode)`), `validation = IpdaValidationMethod(validation)`, `min_rows = max(length*2+1, atr_period+1) if validation is ATR else length*2+1` (mismo patrón que `order_block`/`equal_high` con `atr_period`), `require_min_rows(..., context=f"ipda_fractal(length={length})")` (fix del nombre plural), `find_pivots` → `detect_ipda_expansions(..., high=df["high"], low=df["low"], ...)` → `expansions_to_points(...)` → `df.iloc[points["pos"]].copy()` + columnas de `points` pegadas encima (igual que `swings()`/`fractal()`: fila real del OHLC + columnas calculadas). Caso vacío: mismo patrón que `fair_value_gaps`/`fractal` (df vacío tipado con las columnas de `points`, sin necesidad de reconstruir dtypes a mano — se puede tomar el propio `points` vacío-pero-tipado y pegarlo sobre un slice vacío de `df`).
- Docstring reescrito documentando el nuevo contrato tidy y los 3 métodos de validación.

### 4. `pandas_luarix/__init__.py`
Agregar `IpdaValidationMethod` al import/export de enums, igual que `EqualLevelMethod` etc.

### 5. `pandas_luarix/test_fractals.py`
- Fix del import (línea 11).
- Los 6 tests existentes casi no cambian (siguen probando el formato ancho de `detect_ipda_expansions`, que no cambia de contrato) — solo agregar 1-2 asserts nuevos donde aplique (`validation == "fibonacci"`, `rule3_ok is None` en corrección).
- Tests nuevos: shape de `expansions_to_points` (impulse: 6 filas X..5; correction: 4 filas X,A,B,C con rule3/4 en None; caso vacío; múltiples patrones con `pattern_id` correcto), `validation="none"` (sigue aplicando el filtro duro, pero compliance/rules quedan neutros), `validation="atr"` (error si faltan `high`/`low`; y un test específico de que el ATR se muestrea en X y no se infla con las propias velas del impulso — el caso que motivó la nota de threading-bot).
- Eliminar el `test()` wrapper (queda redundante, pytest ya corre cada `test_*` individualmente y además `test()` matchea el patrón de nombre y se re-ejecuta como séptimo test) y el bloque `__main__` roto (nunca importaba `pandas_luarix`, descartaba el resultado). Reemplazar por un test real: `test_ipda_fractal_accessor_smoke_on_real_data`, que lee `backtests_data/BTCUSDT/1d.csv` (mismo path que usaba el bloque roto), llama `df.smc.ipda_fractal(mode="both")` y valida que no explota y devuelve el schema esperado — con `@pytest.mark.skipif` si el CSV no existe en la máquina.

### 6. `notebooks/pandas_luarix_smc.ipynb`, sección 9
Arreglar la celda `518caf53`: `ipda_fractals()` → `ipda_fractal()`, mostrar el nuevo resultado tidy (conteo de puntos/patrones + `.tail()`), y agregar una celda corta mostrando `validation="atr"` para demostrar la nueva capacidad. Sin gráfico nuevo (fuera de proporción para lo pedido; las demás secciones lo tienen pero overlay de polylines por patrón es un salto de esfuerzo mayor, queda como posible follow-up, no parte de este plan).

## Verificación

1. `pytest pandas_luarix/test_fractals.py -v` — confirmar que el fix de import soluciona el 100% de collection failure actual, y que todo pasa en verde.
2. `pytest pandas_luarix -v` (suite completa) — sin regresiones en `test_pandas_luarix.py`.
3. Prueba manual reproduciendo el caso real que rompía antes (índice tz-aware):
   ```python
   import pandas as pd, pandas_luarix
   df = pd.read_csv("backtests_data/BTCUSDT/1d.csv")
   df["date"] = pd.to_datetime(df["date"]).dt.tz_localize("UTC")
   df = df.set_index("date").sort_index()
   for v in ("fibonacci", "atr", "none"):
       out = df.smc.ipda_fractal(mode="both", validation=v)
       print(v, len(out), out.columns.tolist())
   ```
4. Confirmar mensaje de error correcto (`ipda_fractal(length=...)`, ya no `ipda_fractals`) al llamar con muy pocas filas.
5. Confirmar que no hay `print` colgado (capturar stdout durante una llamada).
6. Re-ejecutar la sección 9 del notebook y confirmar que la celda ya no muestra el `TypeError` guardado sino un resultado real.

### Archivos críticos
- `pandas_luarix/_core/fractals.py`
- `pandas_luarix/smc/accessor.py`
- `pandas_luarix/_core/enums.py`
- `pandas_luarix/__init__.py`
- `pandas_luarix/test_fractals.py`
- `notebooks/pandas_luarix_smc.ipynb`
