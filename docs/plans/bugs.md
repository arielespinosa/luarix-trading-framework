# Bugs y hallazgos importantes

> Cosas ya analizadas — leer antes de volver a investigar el código para no repetir trabajo.

---

## docs/estrategia_nexora_v2.pine — re-arquitectura SMC (sesión actual)

### Discrepancias encontradas entre el Pine original (pre-rewrite) y el pipeline Python real

| # | Tema | Pine original (incorrecto) | Python real (`pipeline.py`/`strategy.py`/`smc_indicator.py`) |
|---|---|---|---|
| 1 | Tendencia | `close > ta.sma(close, 200)` en 4H | `context.trend` = última `TrendZone`, motor SMC (BOS/CHoCH) sobre velas **diarias**, estructura **interna** (`internal_length=5`, no la swing de 50) |
| 2 | Equal Lows | Ventanas `ta.lowest` en 4H, umbral 0.25% relativo | Pivots de 3 barras sobre diario, umbral **ATR**: `abs(nivel_prev - nivel_nuevo) < 0.1 * ATR` |
| 3 | Order Blocks | Patrón de una vela bajista antes de impulso, en 4H | Motor LuxAlgo completo (pivots, BOS/CHoCH, parsed bars, mitigación High/Low) en diario, internos(5)+swing(50) combinados |
| 4 | Peso score sobreventa estocástico | `+10` | `+15` |
| 5 | TP — BB50 middle | BB50 en 4H | BB50 middle del **daily_candle_df** |
| 6 | Ventana de divergencia | Fija `i_div_len=20` | Python parte el buffer `candle_df` (~500 velas, cargado una vez en `_setup()`, nunca refrescado) por la mitad — **artefacto accidental, no diseño deliberado**. Decisión: no replicar, se mantuvo la ventana fija en Pine. |

Pesos reales (`strategy.py:292-354`, rama LONG): Equal Lows +35, Order Block +25, Divergencia +20, Sobreventa +15, BB50 +15, bonus tendencia +10. Umbral: score ≥ 50. Máximo teórico: 120 (no 80 como decía `docs/analisis_estrategia.md`, que está desactualizado).

### Dos piezas de comportamiento que no estaban en ningún diseño previo

1. **Kill-switch del Fractal** (`tick_broke_fractal` en `strategy.py:35-36`, usado en `pipeline.py::on_4h_kline` primera línea): si una vela rompe el rango high/low de un `Fractal` marcado **manualmente** (`app/core/models/market.py`), el pipeline se detiene para siempre (`feed.stop()`). Implementado en el Pine como inputs `i_fractal_high`/`i_fractal_low` + flag irreversible `fractal_broken`.

2. **Cancelación de tranches pendientes + reset al primer TP** (`models.py::StrategyContext.cancel_pending_entries`/`.reset()`, invocado en `pipeline.py::on_order_status_change` cuando `amount_taked_entries == 1` o `all_closed`): en cuanto UNA tranche toca TP, se cancelan las órdenes límite de las que no se llenaron y se resetea el ciclo. El diseño anterior dejaba correr las 3 `strategy.exit()` para siempre, sin cancelar hermanas.

   **Nota sobre la condición `all_closed` de Python**: en la práctica es casi inalcanzable, porque `context.entries` incluye las 3 entries desde que se crean (estado `WAITING` si no se han llenado), y `all_closed` exige que TODAS estén en `(TAKED, STOP_LOSS_BROKEN)` — una entry `WAITING` nunca cumple eso. Si ninguna tranche llega a TP (p. ej. las 3 terminan en SL tras llenarse), el pipeline Python se quedaría sin disparar `reset()` nunca más, bloqueado. En el Pine se añadió una **red de seguridad** deliberada (no es una réplica 1:1): una vez que todo lo que llegó a llenarse ya cerró (`strategy.opentrades == 0` tras haber tenido posiciones abiertas), se libera el ciclo igual, aunque nunca haya disparado un TP. Esto es una mejora intencional sobre el comportamiento Python literal, documentada para que quede claro que es una decisión de diseño y no un error de transcripción.

### Decisión de diseño: aplanado a escalares en el límite de `request.security`

Pine v6 puede técnicamente devolver arrays/UDTs vía `request.security()`, pero con casuísticas de repintado/identidad documentadas como problemáticas. Se optó por devolver una tupla plana de 17 floats (trend, BB50 diario, 5 Order Blocks top/bottom, 5 Equal Lows) en vez de arrays — ver `docs/plans/pine-strategy-rearchitecture.md` para el detalle completo. Los 5 slots por categoría son un margen documentado, no una garantía de paridad con las listas ilimitadas de Python.

### Puntos de mayor riesgo de fallo de compilación (sin poder validar fuera de TradingView)

Estos son los lugares con más probabilidad de necesitar un ajuste si TradingView reporta un error al pegar el fichero:

1. **Tupla de 17 elementos en `request.security()`** (`f_daily_engine()` → destructure de `d_trend, d_bb50_mid, ob_top_1..5, ob_bot_1..5, eql_1..5`). No hay un límite documentado bajo que recordemos para esto, pero es la construcción menos común del fichero.
2. **Parámetros de array tipados explícitamente** en `f_store_ob`/`f_delete_mitigated` (`array<float>`, `array<int>`). Se tipó explícitamente para evitar problemas de inferencia, pero no se pudo compilar para confirmar.
3. **Funciones de nivel superior usadas dentro de `request.security()`**: `f_store_ob`/`f_delete_mitigated` se llaman desde dentro de `f_daily_engine()`, que a su vez se invoca vía `request.security()`. El patrón de `var`/arrays persistentes dentro de una función pasada a `request.security()` es un patrón Pine documentado y de uso común para correr lógica de un timeframe superior, pero no se pudo compilar para confirmar en este entorno.
4. **`strategy.closedtrades.exit_comment(...)`**: función usada para detectar si el cierre fue por TP o SL. Si esta función no existe con ese nombre exacto en la versión de Pine del usuario, es el primer lugar a revisar.

**Acción pendiente para el usuario**: pegar el fichero en el editor de Pine de TradingView y compilar. Si hay errores, son más probables en estos 4 puntos que en el resto del fichero (que reutiliza patrones ya usados en el fichero original que sí compilaba salvo la línea 213).

### `docs/analisis_estrategia.md` está desactualizado

No usar como referencia para trabajo futuro sobre esta estrategia: describe pesos de score viejos (máx. 80, en vez de 120) y afirma que el `SMCIndicator` corre sobre datos 4H, cuando en el código actual corre sobre velas **diarias** (`context.daily_candle_df`). La fuente de verdad es `strategy.py`/`pipeline.py`/`smc_indicator.py` directamente.

### Annual/Semester high-low — valor correcto pero render incorrecto, luego corregido

**Primer fix (valor)**: la versión inicial usaba `ta.highest(high, 252)`/`ta.lowest(low, 252)` (252/126 barras rolling) como aproximación de "annual/semester high-low". Se corrigió para anclarse al año/semestre **calendario** real (igual que `strategy.py`: `year_start = Timestamp(current_dt.year, 1, 1)`), reseteando el máximo/mínimo solo cuando cambia el año o el semestre (H1=Ene-Jun, H2=Jul-Dic), dentro de `f_daily_engine()`. Se devuelven en la misma tupla del motor diario (no `request.security` calls separados).

**Segundo fix (render)**: aun con el valor corregido, seguía viéndose como una escalera de muchos segmentos. Causa: `plot()` dibuja un punto por CADA barra de toda la historia — aunque el valor ya estaba bien calculado por año, `plot()` seguía generando un escalón nuevo en cada cambio de año a lo largo de todo el histórico. El usuario pidió específicamente: una sola línea (con texto) por el año/semestre **en curso**, extendida de 1/1 a 31/12 (o medio año), sin marcar nada de años anteriores. Fix: se reemplazó `plot()` por objetos `line.new()`/`label.new()` con `xloc=xloc.bar_time` y coordenadas de tiempo explícitas (`timestamp(year, month, day, hour, minute)`), redibujados (delete + new, mismo patrón que la caja del Order Block) solo cuando cambia el valor o el año/semestre — así nunca se acumulan líneas de períodos pasados, solo existe el objeto del período actual.

### Pine invierte la dirección del `for` cuando `from > to` (ya corregido)

`RE10045: index 1 is out of bounds, array size is 0` en `f_daily_engine()`, en el loop de insertion sort (`for i = 1 to n_ob - 1`). Causa: a diferencia de lo que asumí al escribirlo, Pine **no** se salta el cuerpo del loop cuando `from > to` sin un `by` explícito — invierte automáticamente la dirección y lo recorre descendiendo (p. ej. `for i = 1 to -1` ejecuta con `i = 1, 0, -1`). Con `n_ob` 0 o 1 (arrays de Order Blocks vacíos, normal en las primeras barras), `n_ob - 1` es -1 o 0, y el loop igual ejecutaba con `i = 1`, intentando `array.get` fuera de rango.

**Fix aplicado**: envolver el for con `if n_ob > 1` antes de entrar (un array de 0 o 1 elementos ya está "ordenado", no necesita el insertion sort). Lección general para cualquier `for` en Pine de este repo: si los límites pueden depender de un tamaño que empieza en 0, envolver explícitamente con un `if` en vez de confiar en que `from > to` no ejecute nada.

Revisados los otros 3 `for` del fichero: los dos loops de `f_store_ob` (scan entre `pivot_bar_idx+1` y `bar_index-1`) son seguros porque el tamaño mínimo de pivot (5 internal, 50 swing) garantiza `from <= to` siempre; el loop de `strategy.opentrades` ya estaba envuelto en `if strategy.opentrades > 0`.

### `strategy.entry()` no tiene parámetro `qty_percent` (ya corregido)

El fichero original (antes de esta reescritura) usaba `strategy.entry("L1", strategy.long, qty_percent=30, ...)` — `qty_percent` **no existe** como argumento de `strategy.entry()` en Pine (`CE10120`). Solo se reportó después de arreglar el bug de la línea 213, porque TradingView se detiene en el primer error de compilación. Como la estrategia ya declara `default_qty_type = strategy.percent_of_equity` en `strategy(...)`, el parámetro correcto es `qty=` — Pine interpreta automáticamente ese valor como porcentaje de equity gracias al `default_qty_type`. No hace falta calcular el porcentaje aparte. Si aparece este mismo patrón en otros `.pine` del repo, aplicar el mismo fix.

### El bug de sintaxis original (ya corregido)

Línea 213 del fichero anterior: `[ob_top, ob_bot, ob_valid] := f_exist_orderblock(...)`. Pine no permite reasignar una tupla de variables existentes con `:=` — solo se puede declarar con `=`; la reasignación de variables ya existentes debe hacerse una por una con `:=`. Lección general para cualquier código Pine futuro en este repo.

---

## docs/salva/nexora_strategy_v3.pine — construcción incremental sobre LuxAlgo intacto

Enfoque distinto a v2: en vez de reconstruir el motor SMC, se parte de una copia intacta de `docs/smc-luxalgo.pine` y se le van agregando elementos de la estrategia uno por uno (ver `docs/plans/pine-strategy-rearchitecture.md`... nota: ese documento es de v2, v3 no tiene su propio doc de referencia todavía, solo este `bugs.md` y el historial del plan mode).

### `request.security` con timeframe `'12M'` no es fiable — Annual se calcula a mano

Al agregar el nivel Annual reusando `drawLevels()` (mecanismo nativo de Daily/Weekly/Monthly) con timeframe `'12M'`, la barra sintética de 12 meses no avanzaba de forma fiable con el tiempo real — quedaba "pegada" a un año viejo (2024) aunque el chart mostrara 2025/2026. Se reemplazó por cálculo manual: `annualHigh`/`annualLow`/`annualYear` acumulados bar a bar en el timeframe del chart (reset cuando cambia `year(time)`), dibujado con `drawAnnualLevel()`. Lección: no usar `'12M'`/`'1Y'` como timeframe de `request.security` para niveles "anuales" — no es fiable en TradingView.

### El mismo gate de `barstate` que usa Daily/Weekly/Monthly congela el nivel Annual al detener Replay

`drawAnnualLevel()` se llamaba dentro de `if barstate.islastconfirmedhistory or (barstate.isrealtime and newBar)` (el mismo gate de Daily/Weekly/Monthly, pensado para no redibujar cada barra histórica por eficiencia). Ese gate solo es `true` al cargar histórico o con barras nuevas en tiempo real/replay — al **detener** el Replay no se vuelve a cumplir, así que la línea quedaba congelada en el último año donde sí se había dibujado. Fix: sacar la llamada del gate y ejecutarla sin condición en cada barra. Daily/Weekly/Monthly probablemente tengan el mismo problema latente (no reportado, no tocado).

### `input.time()` con `defval = timestamp(...)` rompe la compilación — segunda aparición de la limitación const/simple

`Cannot call 'input.time' with argument 'defval'='call timestamp (simple int)'. An argument of 'simple int' type was used but a 'const int' is expected.` — misma clase de problema que `ta.bb()`'s `mult` (ver más abajo, sección de `estrategia_nexora_v2.pine`... bueno, en realidad reportado primero acá en v3): varios parámetros de funciones built-in de Pine exigen **"const"** (literal, conocido en compilación), no solo "simple" — y una llamada a función como `timestamp(2020, 1, 1, 0, 0)`, aunque todos sus argumentos sean literales, Pine la califica como "simple int" como máximo, nunca "const". `input.time()` específicamente exige `defval` "const int".

**Fix**: usar un literal numérico directo (timestamp UNIX en milisegundos) en vez de `timestamp(...)`: `input.time(1577836800000, 'Start', ...)` (= 2020-01-01 00:00:00 UTC). **Lección general, reafirmada**: antes de pasar el resultado de una función built-in de Pine (no solo `ta.*`, también `timestamp()`, posiblemente otras) como argumento de un `input.*` u otra función que exija "const"/"simple", verificar primero si acepta llamadas a función o si hace falta un literal — no asumir que "todos los argumentos son literales" implica que el resultado de la función también lo es.

### Stochastic Oscillator no puede compartir panel con un script `overlay=true`

Pine no permite que un mismo script mande unos `plot()` al panel principal (overlay) y otros a un panel aparte — es todo-o-nada por script. Como `nexora_strategy_v3.pine` es `overlay=true` (para dibujar la estructura SMC sobre el precio), el Stochastic Oscillator (0-100) no se puede graficar en su propio panel ahí. Decisión tomada con el usuario: la función `stochasticOscillator()` queda disponible para la lógica de la estrategia (igual que `is_stochastic_oscillator_in_over_sell` en `strategy.py`), y en pantalla se muestran solo marcadores compatibles con overlay (`plotshape` triángulos al entrar en sobrecompra/sobreventa) en vez del oscilador completo. Si se necesita el oscilador completo en su panel, habría que crear un `.pine` separado con `overlay=false`.

### Caja del Fractal con valores por defecto absurdos tiñe todo el fondo del chart

Al agregar `FRACTAL_GROUP`, `showFractalInput` quedó en `true` por defecto, con `fractalHighInput=1.000.000.000` / `fractalLowInput=0` como placeholders (esperando que el usuario los reemplace por su fractal real). Con esos defaults, la caja semitransparente cubre TODO el rango de precio visible en pantalla (el high real de cualquier activo está muy por debajo de mil millones, y el low por encima de cero), así que el `bgcolor` translúcido de la caja termina tiñendo el fondo completo del chart — el usuario lo confirmó visualmente (fondo "azulado", coincide con `GRAY = #878b94`, un gris con tinte azul, al 90% de transparencia). **Fix**: `showFractalInput` por defecto `false` — mismo criterio que ya se había aplicado en `estrategia_nexora_v2.pine` por la misma razón (`i_show_fractal` también default `false` ahí), pero no se replicó en v3 al construirlo. **Lección**: cualquier input con un rango de placeholder deliberadamente absurdo (para forzar al usuario a configurarlo) debe tener su toggle de visibilidad en `false` por defecto, no solo el valor en sí.

### RESUELTO: motor de estructura (EQL/OB/tendencia interna) ahora corre en diario vía `dailyEngine()`

Lo que estaba documentado como "pendiente" arriba (el motor nativo seguía corriendo en el timeframe del chart) **ya está implementado**. `dailyEngine()` (sección "MOTOR SMC DIARIO" del fichero) adapta la lógica de `leg`/`getCurrentStructure`/`displayStructure`/`storeOrdeBlock`/`deleteOrderBlocks` — el mismo algoritmo LuxAlgo sin modificar, solo sin las llamadas de dibujo — corriendo vía `request.security(syminfo.tickerid, "D", dailyEngine())`, con su propio juego de variables `var` dedicado (sufijo `D`), separado del motor nativo a nivel de script (que ya no se invoca para estructura: se quitaron las llamadas a `getCurrentStructure`/`displayStructure`/`deleteOrderBlocks` del bloque de ejecución).

**Decisiones de diseño tomadas**:
- **Tupla de retorno de `request.security`**: 31 escalares planos — `dTrend` (tendencia interna, 1/-1/0) + 5 Equal Lows (precio+timestamp diario) + 5 Order Blocks internos+swing combinados, ordenados por `top` descendente (precio top/bottom/timestamp/bias). Mismo principio de "5 slots, margen documentado" que `estrategia_nexora_v2.pine`. EQH se calcula internamente (hace falta para que la comparación de umbral ATR del próximo pivot sea correcta) pero no se expone — LONG-only no lo usa.
- **Mitigación de Order Blocks hardcodeada a modo "High/Low"** (el default de `orderBlockMitigationInput`) dentro de `deleteObDaily()`, usando `high`/`low` directo en vez de las variables globales `bearishOrderBlockMitigationSource`/`bullishOrderBlockMitigationSource` — había duda real sobre en qué contexto (diario vs chart) se resolverían esas variables si se referenciaran desde dentro de una función llamada por `request.security`, así que se evitó la ambigüedad por completo. Si el usuario cambia `orderBlockMitigationInput` a "Close", el motor diario NO lo reflejará (limitación conocida, no implementada).
- ~~**Alcance visual reducido**: solo se dibuja el Order Block / Equal Low **activo**~~ — **SUPERADO, ver sección siguiente**: se restauró la visualización completa (EQL/EQH, HH/HL/LH/LL, BOS/CHoCH, Order Blocks internos+swing) acotada a un cupo fijo de eventos recientes.

### RESUELTO: visualización completa de estructura restaurada (EQL/EQH, HH/HL/LH/LL, BOS/CHoCH, Order Blocks internos/swing)

El usuario reportó que tras desactivar el motor nativo (sección anterior) ya no veía ninguna estructura en el chart — solo quedaba el Order Block/Equal Low "activo" (el que alimenta la señal). Se restauró la riqueza visual original, pero alimentada por `dailyEngine()` en vez del motor nativo, para que siga sin cambiar de valor al subir/bajar de timeframe. Decisiones confirmadas con el usuario antes de implementar: **profundidad histórica acotada** (no arrays completos vía `request.security`) y **restaurar tanto la estructura Interna (5 velas) como la Swing (50 velas)**, igual que el indicador original.

**Diseño**:
- Las primeras 31 posiciones de la tupla de `dailyEngine()`/`request.security` **no se tocaron** (mismo orden, mismo contenido) — todo lo nuevo se agregó **al final** de la tupla, que pasó de 31 a **120 escalares**: EQH (10, antes solo se trackeaba el nivel sin guardar historial), Order Blocks crudos internos+swing sin fusionar (40, 5 cada uno — la lista fusionada de 5 que alimenta el score/`existOrderblock4h` **no se tocó**, esto es 100% aditivo), eventos de estructura BOS/CHoCH internos+swing con cupo **3** cada uno (30 — tag/bias/level/originTime/breakTime), puntos swing HH/HL/LH/LL con cupo **3** (9). Pendiente de compilar en TradingView — ver "Riesgo no confirmado" más abajo.
- **Helper nuevo `pushEventD()`** (función top-level, no anidada en `dailyEngine()` — mismo motivo que `storeObDaily`/`deleteObDaily`) para el push+cupo-3 de los eventos de estructura. El tag CHOCH/BOS se decide comparando contra el **trend previo a la reasignación** (capturado en una variable local justo antes de `...TrendD := ...`), mismo criterio que el nativo `displayStructure()`.
- **Hallazgo clave**: todos los inputs/toggles necesarios (`showInternalsInput`, `showStructureInput`, `showSwingsInput`, `showEqualHighsLowsInput`, `showInternalOrderBlocksInput`, `showSwingOrderBlocksInput`, sus colores/tamaños, los filtros `showInternalBullInput`/`showInternalBearInput`/`showSwingBullInput`/`showSwingBearInput`) ya existían en el fichero — quedaron huérfanos cuando se desactivó el motor nativo. Esta restauración **re-cablea esos inputs**, no crea controles nuevos. `internalOrderBlocksBoxes`/`swingOrderBlocksBoxes` (los arrays de `box` ya pre-creados en `barstate.isfirst` para el motor nativo, nunca alimentados) también se reutilizaron tal cual.
- **4 helpers de dibujo top-level** (reciben arrays por parámetro, igual patrón que `storeObDaily`): `drawObBoxSetD` (Order Blocks crudos, interno y swing comparten la función), `drawLevelSetD` (EQL/EQH, línea punteada con `extend.right` desde el origen — mismo estilo que `activeEqlLine`, NO el segmento fijo del nativo), `drawStructEventSetD` (BOS/CHoCH, línea FIJA sin extend desde `originTime` hasta `breakTime`, sí respeta el filtro ALL/BOS/CHOCH), `drawSwingPointSetD` (HH/HL/LH/LL, solo aplica a estructura swing). Todos con guard `n = math.min(array.size(destino), array.size(datos))` antes del `for` — necesario en `drawObBoxSetD` porque `internalOrderBlocksSizeInput`/`swingOrderBlocksSizeInput` son configurables 1-20 pero el cupo del motor diario es fijo en 5; sin el `min`, un usuario con el size input >5 rompería con índice fuera de rango.
- **`modeInput` (Historical/Present) no se conectó** a esta nueva visualización — su semántica original (borrar+recrear un único objeto) no aplica al modelo de "ventana acotada de N eventos". Queda sin repurposing por ahora; si hace falta, ver la "Propuesta" descartada en el plan de esta sesión (P RESENT = solo el evento más reciente).
- Las llamadas dead `drawOrderBlocks(true)`/`drawOrderBlocks()` (leían de los arrays `orderBlock` nativos, nunca poblados) se **reemplazaron** por `drawObBoxSetD(...)` sobre los mismos `box` ya creados, alimentados con los datos crudos del diario.

**Riesgo no confirmado**: el tamaño final de 120 escalares en la tupla de `request.security` — compiló bien en la sesión anterior con 31, este es terreno nuevo (~4x más grande). Si TradingView lo rechaza, el primer ajuste a probar es bajar el cupo de eventos de estructura/puntos swing de 3 a 2 (ver plan de esta sesión, archivado).
- **FVG y Premium/Discount zones no se tocaron** — siguen en el timeframe del chart, ya que son independientes de `leg`/`getCurrentStructure` y `strategy.py` no las usa para el score.
- **Señal de entrada (`entrySignal4h`) es VISUAL ÚNICAMENTE** — un `label.new` con el score y los 3 niveles hipotéticos de tranche. No hay `strategy.entry()`, el fichero sigue siendo `indicator()`. Dispara solo en flanco de subida (`canEnter4h and not canEnter4h[1]`) para no repetir la misma señal mientras la condición se mantiene.
- **Pesos de score**: Equal Lows +35, Order Block +25, Divergencia +20, Sobreventa +15, BB50 +15, tendencia +10 (umbral default 50) — mismos que `estrategia_nexora_v2.pine`, confirmados contra `strategy.py`.

**Riesgos no confirmados por compilación** (validar en TradingView):
1. ~~Tamaño de la tupla de `request.security` (31 escalares)~~ — **confirmado OK**: el fichero compiló y corrió, el error real reportado fue en runtime, no en la tupla.
2. ~~`storeObDaily`/`deleteObDaily` como funciones top-level llamadas dentro de `dailyEngine()`~~ — **confirmado OK**: el patrón resuelve correctamente el contexto diario.
3. Cada pieza nueva (`existEquals4h`, `existOrderblock4h`, `stochDivergence`, `calcScore4h`) es candidata a los mismos errores de calificación "const/simple" ya vistos varias veces en esta sesión — sin reportes de error en esta categoría hasta ahora.

### RESUELTO (runtime): `array.get()` index out of bounds dentro de `dailyEngine()` — Pine NO hace cortocircuito en `and`/`or`

**Error real reportado**: `Error on bar 35: In 'array.get()' function. Index -1 is out of bounds, array size is 2. at dailyEngine():1071`.

**Causa raíz** (gotcha de Pine no documentado de forma prominente, pero real y reproducible): a diferencia de la mayoría de lenguajes, **Pine Script evalúa SIEMPRE ambos operandos de `and`/`or`**, incluso cuando el primer operando ya decide el resultado. En el insertion-sort del aplanado de Order Blocks (combinar `internalObTopD`+`swingObTopD`, ordenar por `top` descendente):

```pine
while j >= 0 and array.get(workTopD, j) < keyTop
    ...
    j -= 1
```

Cuando `j` llega a `-1`, Pine evalúa igualmente `array.get(workTopD, -1)` aunque `j >= 0` ya sea `false` — no hay cortocircuito que evite la segunda mitad de la expresión. Esto rompe con índice negativo fuera de rango.

**Fix aplicado** (`dailyEngine()`, ~línea 1063): separar el chequeo de límites en su propia rama `if` ANTES de tocar el array — las ramas `if`/`else if`/`else` sí cortan en seco (solo se ejecuta la rama que matchea), a diferencia de una expresión `and` compuesta:

```pine
keepGoing = true
while keepGoing
    if j < 0
        keepGoing := false
    else if array.get(workTopD, j) < keyTop
        ...
        j -= 1
    else
        keepGoing := false
```

**Fix preventivo relacionado**: el mismo riesgo existía (sin haber producido error aún, pero por el mismo motivo estructural) en `storeObDaily()` — el guard era `not na(pivotBarIdx) and pivotBarIdx < bar_index`, sin chequear `pivotBarIdx >= 0`. `pivotBarIdx` (`bar_index - 5` interno o `bar_index - 50` swing) puede ser negativo en las primeras barras del histórico diario, y como SÍ se usa después en `array.get(parsedHighsArr, pivotBarIdx)`, se agregó `pivotBarIdx >= 0` al guard por seguridad.

**Lección general para todo el fichero**: cualquier `while`/`if` que combine con `and`/`or` un chequeo de límites (`j >= 0`, `i < size`, `not na(x)`) con un acceso a array/objeto que depende de ese límite (`array.get(arr, j)`, `arr.get(i)`) **debe separarse en ramas `if` anidadas**, nunca en una sola expresión booleana compuesta — Pine evaluará el acceso igual aunque el límite ya lo descarte.

### RESUELTO (visual): geometría de EQL/EQH mal dibujada — faltaba el tiempo de ORIGEN del pivot

**Reporte del usuario**: tras restaurar la visualización (sección anterior), comparó `Nexora v3` contra el indicador nativo `SMC` (LuxAlgo) superpuestos en el **mismo gráfico de 1D** y encontró 3 síntomas: (1) EQL/EQH "solo muestra el elemento" (no se ve como línea), (2) algunos elementos coinciden con el SMC nativo y otros no, (3) el texto de las etiquetas se ve descentrado ("en SMC es como centrado, pero acá se ha corrido").

**Causa raíz (confirmada por inspección de código, no especulación)**: el nativo `drawEqualHighLow()` dibuja un **segmento fijo** entre el pivot ANTERIOR (`p_ivot.barTime`, el último pivot bajo/alto visto, sea o no "equal") y el pivot ACTUAL (`time[size]`), con el label centrado a la mitad. El port a `dailyEngine()` solo guardaba **un** timestamp por evento (el de confirmación) — nunca declaró el equivalente a `p_ivot.barTime` (el tiempo de origen). Para compensar esa falta de dato, `drawLevelSetD()` dibujaba una línea **degenerada** (mismo punto en `x1`/`x2`) con `extend.right`, imitando el patrón de `activeEqlLine` (que es para el nivel "activo", no para historial) — eso no es lo que muestra el nativo, y explica los 3 síntomas a la vez.

**Fix aplicado**:
- Se agregó `var int equalLowTimeD = na` / `var int equalHighTimeD = na` (equivalente a `p_ivot.barTime`), actualizados en **cada** formación de pivot equal (no solo en match), justo antes de la línea donde el nivel se actualiza.
- Se agregaron arrays capados `eqlOrgTimeArrD`/`eqhOrgTimeArrD` (cupo 5 c/u) que guardan el tiempo de origen (`equalLowTimeD`/`equalHighTimeD` **antes** de actualizarse) junto al de confirmación ya existente — **+10 campos al final de la tupla de `request.security`, que pasa de 120 a 130 escalares**.
- `drawLevelSetD()` ahora recibe también el array de tiempos de origen; dibuja `set_first_point(origin)`/`set_second_point(confirm)` (sin `extend` — se quitó `extend.right` de la creación de las líneas en `barstate.isfirst`) y centra el label en el **tiempo medio** (`org + (tm-org)/2`, vía `xloc.bar_time` — no `xloc.bar_index` como el nativo, porque acá el dato es diario y el chart puede estar en otro timeframe).
- Mismo fix de centrado aplicado a `drawStructEventSetD()` (eventos BOS/CHoCH): el nativo `drawStructure()` también centra su label (`math.round(0.5*(p_ivot.barIndex+bar_index))`), y el port lo anclaba al tiempo de quiebre sin centrar — menos notorio visualmente pero mismo tipo de error.
- **Gotcha de tipos nuevo encontrado al implementar el centrado**: el operador `/` en Pine devuelve **`float` aunque ambos operandos sean `int`** (p. ej. `(tm - org) / 2` con `tm`/`org` tipo `int` da `float`, no división entera). `chart.point.new()` exige `series int` para el parámetro de tiempo — sin un cast explícito con `int(...)` alrededor de todo el cálculo del punto medio, esto rompe con `"series float" was used but "series int" was expected`. Mismo tipo de error de calificación de tipo que `ta.bb`'s `mult`/`input.time`'s `defval`, pero por una razón distinta (operador aritmético, no parámetro de función) — **lección nueva**: cualquier aritmética con valores `int` de tiempo que vaya a un parámetro `int` (`chart.point.new`, etc.) debe envolverse en `int(...)` si involucra `/`, incluso si "debería" dar un entero.

**Causa raíz adicional encontrada en la misma revisión — tamaños de ventana hardcodeados en vez de usar los inputs del usuario**: el nativo llama `getCurrentStructure(equalHighsLowsLengthInput, true)` (equal, default 3) y `getCurrentStructure(swingsLengthInput, false)` (swing, default 50) — ambos con el tamaño de ventana como **input configurable**. El port a `dailyEngine()` tenía esos tamaños **hardcodeados como literales `3` y `50`** (coincide con los defaults, por eso no se notaba hasta que se compara con cuidado o el usuario cambia el input). Si el usuario alguna vez cambia `equalHighsLowsLengthInput`/`swingsLengthInput`, el motor diario divergiría silenciosamente del nativo. **Fix**: reemplazados todos los usos (`high[N]`, `low[N]`, `ta.highest(N)`, `ta.lowest(N)`, `time[N]`, `bar_index - N`) por las referencias a los inputs correspondientes. La estructura **interna** (5 velas) sí está correctamente hardcodeada en ambos lados — el nativo también la llama con el literal `5` (`getCurrentStructure(5, false, true)`), así que ahí no había bug.

### RESUELTO (diseño): cupo de visualización subido de 5/3 a 20/10 — el SMC nativo no "mitiga" EQL/estructura

**Reporte del usuario tras el fix de geometría anterior**: "ya dibuja bien" (la geometría quedó correcta) pero "sigue sin marcar las mismas estructuras que SMC nativo... algunos que en teoría deberían estar mitigados, como algunos EQL, los pone" — comparando ambos indicadores en el mismo gráfico de 1D.

**Causa raíz (no era un bug de posición)**: el indicador SMC nativo **no tiene ningún concepto de "EQL/EQH mitigado"**. En su modo por defecto (`Mode = Historical`), `drawEqualHighLow()`/`drawStructure()` nunca borran las líneas/labels que crean — solo reasignan la variable de referencia a un objeto nuevo, dejando el anterior dibujado para siempre. Esto significa que el nativo muestra **TODO el historial** de EQL/EQH/BOS-CHoCH del chart simultáneamente, incluyendo marcas "viejas" que visualmente parecen ya quebradas por el precio actual (pero el nativo nunca las quita — eso no es mitigación, es que nunca hubo lógica de borrado para empezar). Nexora, por decisión ya acordada con el usuario ("profundidad histórica acotada", para evitar arrays sin límite vía `request.security`), solo mostraba los últimos 5 EQL/EQH y los últimos 3 eventos de estructura — así que al comparar 1:1, el nativo siempre mostraba más marcas (las antiguas que Nexora ya había descartado del cupo). Confirmado con el usuario: subir el cupo bastante, sin pasar al patrón de arrays sin límite (más riesgoso, no confirmado en este proyecto).

**Fix**: cupos subidos de 5→20 (EQL, EQH, Order Blocks internos/swing crudos) y de 3→10 (eventos de estructura BOS/CHoCH interno/swing, puntos swing HH/HL/LH/LL). La tupla de `request.security` pasó de 130 a **431 escalares**. Decisiones de implementación:
- Las primeras 31 posiciones (score: `dTrend`, `eql1..5`/`eqlT1..5`, `ob1..5`) **siguen sin tocarse** — el cupo más grande es 100% aditivo, no cambia el comportamiento del score/señal de entrada.
- Nuevos helpers `getF(array<float>,i)`/`getI(array<int>,i)`/`getS(array<string>,i)` (top-level, junto a `pushEventD`) para acortar el patrón `i < array.size(a) ? array.get(a,i) : na`, repetido ~400 veces.
- `pushEventD()` ahora recibe el cupo como parámetro (`cap`) en vez de tenerlo hardcodeado a 3, para poder reusarlo con 10.
- `internalOrderBlocksSizeInput`/`swingOrderBlocksSizeInput` (inputs ya existentes, rango 1-20) se subieron de default 5 a default **20** — coincide exactamente con el nuevo cupo del motor diario, así el usuario ve el cupo completo sin tener que tocar nada.
- `drawObBoxSetD`/`drawLevelSetD`/`drawStructEventSetD`/`drawSwingPointSetD` no cambiaron de firma (ya recibían arrays por parámetro) — solo los `array.from(...)` en los call-sites pasaron de 5/3 elementos a 20/10.
- Verificación hecha con `diff` línea por línea (no solo visual) entre la tupla de retorno y el destructure de `request.security`, normalizando espacios — confirmado **431 campos, orden idéntico en ambos lados**.

**Riesgo no confirmado**: 431 escalares es ~3.3x el tamaño ya confirmado-OK de 130 — sin precedente conocido en este proyecto a esta escala. Si TradingView lo rechaza, el ajuste más simple es bajar el cupo (p. ej. 20→12, 10→6) antes de reconsiderar la arquitectura — los cupos son constantes literales fáciles de cambiar (`> 20`/`> 10`/`for index = 1 to 20`/`for index = 1 to 10`), no requieren tocar la lógica.

### `ta.bb()` con el parámetro `mult` pasado por función definida por el usuario rompe la compilación

`Cannot call 'ta.bb' with argument 'mult'='mult'. An argument of 'series float' type was used but a 'simple float' is expected.` — `ta.bb()` exige que su parámetro `mult` sea "simple float" (calificador fijo, no puede variar barra a barra). Al envolverlo en una función propia (`bb50(int length, float mult) => ta.bb(close, length, mult)`), Pine eleva el parámetro `mult` a "series float" dentro de la función — **los parámetros de funciones definidas por el usuario en Pine se tratan como "series" para fines de calificación de tipo, sin importar el calificador del argumento real en el sitio de la llamada**. `length` no tuvo este problema (acepta "series int"), solo `mult`.

**Fix**: no envolver `ta.bb()` en una función propia cuando se le pasan inputs configurables — llamarlo directo en el sitio de uso: `ta.bb(close, bb50LengthInput, bb50MultInput)`. Esto explica por qué en v2 `f_bb50() => ta.bb(close, 50, 2)` funcionaba: usaba constantes literales, nunca parámetros de función. **Lección general**: cualquier función `ta.*` de Pine con un parámetro que exija "simple"/"const" (no solo `ta.bb`'s `mult` — revisar la documentación de cada una antes de envolverla) no se debe envolver en una función propia si ese parámetro viene de un input configurable; llamarla directo.

## `pandas_luarix` — gotchas del port `SMCIndicator`/LuxAlgo (`app/tradingview/`) que la nueva librería NO debe repetir

Contexto: `pandas_luarix/` (accessors `.smc`/`.structure` sobre `pd.DataFrame`) es una librería nueva e independiente — NO importa `app/tradingview/`. El código de `app/tradingview/smc_indicator.py` (port bar-a-bar de Pine LuxAlgo) se usó solo como referencia algorítmica para el primer batch de indicadores (swings, equal highs/lows, BOS/CHoCH, order blocks, fair value gaps, liquidity sweeps). Hallazgos de esa referencia que se evitaron deliberadamente en el diseño nuevo:

1. **Campos muertos en `SMCConfig`** (`app/tradingview/types.py:309-322`): `max_swing_obs`, `max_internal_obs`, `detect_trailing` se declaran pero nunca se leen en `smc_indicator.py`. El cap real de order blocks es un literal hardcodeado `100` en `_store_order_block` (línea 684), no controlado por config. → En `pandas_luarix` todo parámetro expuesto se consume realmente en la implementación; no hay cap de retención de order blocks (se retienen todos, mitigados incluidos, con flag).
2. **Default de ATR inconsistente**: `_compute_atr(..., period=200)` es el default interno de `SMCIndicator.run()` (`smc_indicator.py:97`), pero el caller real (`contexts.py:216`) precalcula `ta.atr(..., 100)` y lo inyecta vía `precomputed_atr`, pisando silenciosamente el default de 200. → `pandas_luarix` usa `atr_period=14` como único default explícito en todo helper que consuma ATR (`_core/volatility.py`), siempre como kwarg explícito, nunca heredado de un objeto de config compartido.
3. **Borrado destructivo de order blocks/FVG mitigados en vez de flag**: `_delete_order_blocks` (líneas 710-720) hace `ob.mitigated = True` y ACTO SEGUIDO `obs.pop(idx)` — el flag queda en un objeto ya removido de la única lista que lo referencia. Mismo patrón en `_delete_fair_value_gaps`. → `pandas_luarix` retiene SIEMPRE las filas mitigadas/filled con su columna booleana (`mitigate_order_blocks`, `mark_filled_fvgs` en `_core/`); `include_mitigated`/`include_filled` solo filtran la vista devuelta.
4. **Threshold de FVG nunca implementado**: `threshold = 0.0` hardcodeado (líneas 758-759), simulando una feature que nunca se calculó de verdad. → `pandas_luarix.smc.fair_value_gaps()` implementa un filtro de tamaño mínimo real y funcional (`min_gap_atr_multiple`, comparado contra `ATR(atr_period)`), no un parámetro decorativo.
5. **Dos algoritmos de Equal High/Low incompatibles conviviendo sin resolver**: el ATR/pivot-based (dentro de `_get_current_structure`) y el pct-based (`find_equals_in_ohvl`/`_group_equal_pct`) son funciones separadas, hay que invocar la segunda a mano y pisar `result.equal_highs/equal_lows`. → `pandas_luarix.structure.equal_high/equal_low` exponen ambos vía `method: EqualLevelMethod = ATR_PIVOT | PCT_RANGE`, con default explícito y documentando qué parámetros aplican a cada rama.
6. **Multiplicador de alta volatilidad hardcodeado**: `high_vol_bar = (h - l) >= 2 * vol` (línea 130), el `2` es literal. → `pandas_luarix` lo expone como `high_vol_multiplier` explícito en `_core/volatility.py::parsed_high_low`.
7. **Bug propio encontrado durante la implementación (no viene de la referencia)**: al construir `structure.swing_high()`/`swing_low()`/`swings()`, la primera versión devolvía la fila de la vela de **confirmación** del pivot (posición `i`, donde el algoritmo de detección "se entera" de que hubo un pivot) en vez de la vela de **origen** (posición `i - length`, donde realmente ocurrió el extremo de precio). Como el valor del pivot (`pivot_high`/`pivot_low`) se guarda en `find_pivots` en la posición de confirmación pero representa el precio de `length` barras atrás, usar `df.loc[pivot_high.notna()]` directamente selecciona la vela equivocada — el contenido de esa fila (open/high/low/close de la vela de confirmación) no coincide con el nivel de precio que describe. Fix: restar `length` a las posiciones de confirmación antes de indexar (`pivot_high.notna().to_numpy().nonzero()[0] - length`). Lección: cuando una serie "sparse" (NaN salvo en el bar de confirmación) representa un valor que en realidad pertenece a una barra anterior (por `shift(length)`), hay que propagar ese desfase a cualquier indexación posicional derivada de ella, no solo al valor.
8. **Categóricos como `Enum`, no strings sueltos**: la referencia usa strings mágicos (`ob_filter="Atr"`, `ob_mitigation="High/Low"`) sin validación. → `pandas_luarix._core.enums` define `EqualLevelMethod`, `ObMitigation`, `VolatilityMethod`, `LiquidityLevels` como `class X(str, Enum)`; cada método coacciona el valor recibido con `EnumType(value)`, dando `ValueError` automático ante valores inválidos.
9. **Bug propio, encontrado por un reporte del usuario (`equal_high` devolvía `[]`) — dos causas reales apiladas, no solo un parámetro mal pasado**:
   - **Defaults mal elegidos**: `equal_high`/`equal_low`/`equal_high_low` heredaban `length=50` de `swings`/`bos_choch`/`order_blocks`, pero en `SMCConfig` el lookback de equal-highs/lows es un campo independiente y mucho más corto (`equal_length`, default `3`). Fix: `length` default bajado a `3` en esos tres métodos (el resto de `structure` mantiene `50`, que sí coincide con `swing_length`).
   - **Bug de cómputo real en `compute_atr`**: usaba `tr.ewm(alpha=1/period, adjust=False, min_periods=period)`, que arranca la recursión de Wilder desde la primera barra de la serie. La referencia (`SMCIndicator._compute_atr`) en cambio **siembra el ATR con el promedio simple (SMA) de las primeras `period` barras** y solo desde ahí aplica la recursión de Wilder — son fórmulas matemáticamente distintas (no solo una reimplementación equivalente) que divergen sistemáticamente por cientos de barras (medido: ATR(200) en la barra 450 daba 455.48 vs 508.87 de la referencia, ~10% de diferencia), suficiente para que pares de equal-highs/lows caigan del lado equivocado del umbral `equal_threshold * ATR`. Fix: `compute_atr` ahora siembra con `tr.iloc[:period].mean()` y aplica `.ewm(adjust=False)` solo sobre la cola, arrancando la recursión en ese punto — validado bit-a-bit (diferencia máxima 0.0) contra la referencia en una serie de 3241 barras.
   - También se corrigió `detect_equal_levels_atr_pivot` para usar comparación estricta `<` (la referencia usa `abs(...) < threshold`, `pandas_luarix` tenía `<=`).
   - Con ambos fixes + defaults alineados (`length=3`, `atr_period=200` — el default real de `SMCIndicator._compute_atr` cuando no se pasa `precomputed_atr`), `equal_high`/`equal_low` con **cero argumentos explícitos** replican exactamente (23/23 y 21/21 grupos, mismos índices) a `SMCIndicator(SMCConfig()).run(df)` con config y ATR puramente por defecto. Test de regresión: `test_equal_high_low_matches_reference_smc_indicator` en `test_pandas_luarix.py`.
   - **Lección general**: al portar un indicador con ATR/Wilder u otro suavizado recursivo, "misma fórmula en teoría" no basta — hay que validar bit-a-bit contra la referencia, porque el manejo del arranque/warmup (SMA-seed vs EMA-cold-start) puede divergir silenciosamente por cientos de barras sin lanzar ningún error, solo produciendo resultados sutilmente distintos (grupos/eventos de menos, no un crash).

Es documentación, no código del que `pandas_luarix` dependa.

---

## `fastapi_server/` — API HTTP sobre `pandas_luarix` (sesión actual)

### Bug real encontrado y corregido: `BinanceMarketDataProvider.get_historical_candles` crasheaba con rango de fechas sin velas

`app/brokers/market_data/binance.py:34` (ahora eliminado) tenía un `print(len(klines), klines[-1])` de debug dejado en el código. Cuando `client.get_historical_klines(...)` devuelve una lista vacía — rango de fechas anterior al listing del símbolo en Binance, o `start_date > end_date` — ese `klines[-1]` lanza `IndexError: list index out of range`, y la excepción se propaga sin capturar hasta un `500 Internal Server Error` en cualquier endpoint de `/indicators/*` o `/smc/*`, saltándose por completo el `if df.empty: raise NoDataError` de `fastapi_server/services/market_data_service.py` (nunca se llega a ejecutar esa línea).

Fix: se eliminaron los dos `print` de debug (`Downloading historical candles...` y `print(len(klines), klines[-1])`); `get_historical_candles` ahora devuelve un DataFrame vacío en ese caso, que `market_data_service.fetch_ohlcv` convierte correctamente en un `404` (`NoDataError`).

Verificado tras el fix con `curl` real contra el servidor: `start_date=2005-01-01` (antes del listing de BTCUSDT) y `start_date > end_date` ahora devuelven `404 {"detail": "No data returned from Binance for ..."}` en vez de `500`. También se probaron símbolos inválidos (`ZZZZZZ`, `btcusdt` en minúscula) — esos SÍ lanzan `BinanceAPIException` antes de llegar al bug (ya estaba cubierto por el `except BinanceAPIException` existente), así que el `IndexError` solo se disparaba en el caso específico de "símbolo válido pero cero velas en el rango".

**Lección**: cualquier código que llame a `get_historical_candles`/`get_historical_klines` con un rango de fechas arbitrario (elegido por un usuario final vía API, no un desarrollador en un notebook) debe asumir que la lista de klines puede venir vacía sin que Binance lance excepción — no solo "symbol inválido" dispara el `except`, un rango sin datos es un camino silencioso distinto.

### Decisión de diseño: taxonomía de grupos de la API (`indicator`/`smc`) vs. accessors de Python (`.structure`/`.smc`/`.indicators`)

La API solo expone **2 grupos** al cliente web (`group: "indicator" | "smc"`, rutas `/indicators/*` y `/smc/*`), pero internamente `pandas_luarix` ahora tiene **3 accessors** de Python: `.structure` (pivots/BOS/CHoCH/order blocks), `.smc` (liquidity sweeps/fair value gaps) y `.indicators` (nuevo — indicadores técnicos clásicos: BB50, Stochastic Oscillator). Tanto `.structure` como `.indicators` caen dentro del grupo API `"indicator"`; solo `.smc` mapea al grupo `"smc"`. Esto es intencional: la agrupación del catálogo (`fastapi_server/catalog/indicators.py`) es una taxonomía de cara al cliente, no un espejo 1:1 del namespace interno de Python.

`pandas_luarix/indicators/accessor.py` (`IndicatorsAccessor`, registrado como `df.indicators`) portó `bb50` (usa `pandas_ta_classic.bbands` directamente, igual que la referencia `app/tradingview/bbands.py`, para no reintroducir el tipo de bug de reimplementación manual documentado arriba con ATR/Wilder) y `stochastic_oscillator` (rolling min/max + SMA, puerto directo de `app/tradingview/stochastic_oscillator.py`, sin dependencias externas). A diferencia de `.structure`/`.smc` (que devuelven un subconjunto disperso de filas — eventos detectados), estos dos devuelven **una fila por cada vela del rango pedido** (con `null` en las columnas del indicador durante su período de warm-up).

**Actualización (sesión posterior): `.structure` fue eliminado, todo vive en `.smc`.**
El usuario consolidó `pandas_luarix/structure/` dentro de `pandas_luarix/smc/accessor.py` — la carpeta `structure/` ya no existe, y `SMCAccessor` ahora expone los 12 métodos (los 10 que antes eran de `.structure` + `liquidity_sweep` + `fair_value_gaps`). `df.structure` ya no existe (confirmado con `hasattr`). La taxonomía de grupos de la API (`"indicator"`/`"smc"`) NO cambió — sigue siendo una capa de cara al cliente independiente del namespace de Python; ambos grupos ahora se sirven desde el mismo accessor `df.smc` (más `df.indicators` para bb50/stochastic).

**2 bugs reales que la consolidación introdujo (encontrados ejecutando cada método directamente, corregidos en la misma sesión):**
1. `pandas_luarix/smc/accessor.py` no importaba `check_positive_float` de `_core.validation` tras el merge — rompía con `NameError` a 6 de los 12 métodos (`equal_high`, `equal_low`, `equal_high_low`, `bullish_order_block`, `bearish_order_block`, `order_blocks`). Fix: agregar el import faltante.
2. `liquidity_sweep` seguía instanciando `structure = StructureAccessor(df)` (clase ya eliminada) para llamar a `.swing_high()`/`.equal_high()`/etc. Como esos métodos ahora viven en la misma clase, el fix fue `structure = self`.

De paso se limpiaron un `__init__` duplicado y un import duplicado de `EqualLevelMethod` que quedaron del merge (ambos inocuos, pero confusos). **Lección**: al consolidar dos clases/módulos en uno, revisar explícitamente (a) que todos los imports usados por el código movido sigan resueltos en el nuevo archivo, y (b) que ninguna referencia interna (`self`, nombres de clase) quede apuntando a la estructura vieja — un merge que "solo mueve código" puede romper silenciosamente varias rutas si no se ejecuta cada método afectado tras el cambio.

### Contrato de "elementos visuales" (`{"elements": [...]}`) — reemplazo completo de `{"data": [...], "count": N}`

El frontend Next.js (`/markets/chart`) solo dibuja 5 tipos de objeto (`marker`, `line`, `box`, `line_series`, `multiline_series`); antes de este cambio, cada uno de los 12 endpoints de indicador devolvía filas crudas de pandas y el frontend tenía un conversor a mano por indicador. Se movió esa conversión al backend (`fastapi_server/services/visual_elements.py`, funciones `convert_<indicador>`), reemplazando por completo el envelope viejo — no coexisten los dos formatos, no hay query param de compatibilidad. `fastapi_server/services/serialization.py` se recortó (se eliminaron `groups_to_rows`/`grouped_rows_response`/`grouped_rows_pair_response`, ya sin uso) pero se mantuvo `rows_response`/`dataframe_to_rows` porque `/brokers/candles` (velas OHLCV crudas, endpoint no relacionado con indicadores) sigue usándolas sin cambios.

Detalles no obvios de la conversión (para no tener que re-derivarlos):
- `direction` solo viaja en `order_blocks`/`fair_value_gaps` (los combinados); `bos_choch` y `liquidity_sweep` NO lo llevan aunque su fila cruda sí tenga una columna de dirección — decisión explícita del contrato, no un olvido.
- `bullish_order_block`/`bearish_order_block` (rutas de un solo lado) llevan `direction` **fijo** (`1`/`-1`, no leído de columna, porque esas rutas no tienen columna `direction`); solo `order_blocks` combinado lo lee de la fila.
- `equal_high_low` cambió de comportamiento: antes devolvía `{"equal_high":[...], "equal_low":[...]}`, ahora es una sola lista `elements` plana con ambos `sub_kind` mezclados.
- `bb50` usa claves `lower`/`middle`/`upper`; `stochastic_oscillator` usa `slowK`/`fastD` (camelCase, distinto a propósito) + `upper_trigger`/`lower_trigger` como campos raíz del elemento (constantes, no series) — coincide con `INDICATOR_VISUAL_SCHEMAS` del frontend.
- `IndicatorMetadataOut.output_kind` fue reemplazado por `kind` (mismos 5 valores que arriba, más eliminado `"rows"`/`"grouped_rows"`/`"grouped_rows_pair"`/`"series"` que ya no describen nada real).

### Divergencia genérica (`df.analysis.divergence`) y Fractal (`df.smc.fractal`) — nuevo grupo API `"analysis"`, nuevo accessor `df.analysis`

**Divergencia**: en vez de "divergencia RSI"/"divergencia MACD" por separado, un único detector (`pandas_luarix/_core/divergence.py::detect_divergence`) que compara pivotes CONFIRMADOS de **cualquier serie** (`indicator: pd.Series`, se le pasa lo que sea — hoy solo existe Stochastic en `df.indicators`, pero funciona igual con RSI/MACD/CVD/etc. el día que existan) contra el precio en esas mismas barras. Decisión clave: los pivotes se detectan **solo sobre el indicador** (reusando `find_pivots(indicator, indicator, length)` — pasar la misma serie dos veces pivota una serie única, mismo truco que ya usaba `stochastic_oscillator` internamente), no se intenta emparejar pivotes de precio y de indicador detectados por separado (eso sí sería ambiguo — ¿qué pasa si no hay un pivote de precio cercano a uno del indicador?). Las 4 clasificaciones (regular/hidden × bullish/bearish) son comparaciones directas de signo entre `price[p2] vs price[p1]` y `indicator[p2] vs indicator[p1]` en los pares de pivotes consecutivos.

**Gotcha real al construir el fixture de test**: la primera versión del fixture sintético fallaba silenciosamente (devolvía `EMPTY`) porque confundí "pivote bajo del indicador" con "valor bajo/alcista del indicador" — puse SPIKES HACIA ARRIBA pensando que servirían como pivotes bajos, cuando `find_pivots` los detectó (correctamente) como pivotes ALTOS. Un pivote bajo de una serie es un mínimo local de esa serie, sin importar qué signifique semánticamente ese valor para el indicador. Además, un fixture con solo 2 picos aislados sobre una meseta plana no basta — `compute_leg` necesita que la serie vuelva a formar un pivote alto claro ENTRE los dos pivotes bajos para "resetear" el estado del leg y confirmar el segundo como un evento nuevo; con una meseta plana entre medio, el algoritmo no confirma el segundo pivote. Fix: fixture con una onda real (meseta alta → valle → meseta alta → valle más alto/bajo → meseta alta), igual que ya advertía `pandas_luarix/tests/builders.py` sobre construir fixtures con pivots "compactos" y verificados a mano.

**Fractal**: reutiliza literalmente la misma primitiva (`find_pivots`) y el mismo patrón origen/confirmación que `_swing_side`, pero en vez de devolver un marker de una vela, devuelve una caja (`top`/`bottom` = high/low de la vela de origen, horizontal hasta la vela de confirmación `length` barras después). No hay lógica nueva de detección, solo una forma de salida distinta sobre el mismo cálculo — decisión explícita para no duplicar el algoritmo de pivots una tercera vez.

### `id` estable en elementos "SMC" — para un futuro tab "Propiedades" 100% frontend

El frontend va a agregar un tab de edición manual de valores (no de estilo) a cada elemento SMC (pivots/equal levels/BOS-CHoCH/order blocks/liquidity sweep/FVG/fractal/divergence — no a bb50/stochastic, que son series densas sin "vela de origen" reasignable). Esa edición vive 100% client-side (sin base de datos nueva en el backend); lo único que necesitaba el backend era un `id` determinístico por elemento para que el frontend pueda reasociar un override guardado tras recalcular. Implementado como un parámetro opcional `indicator_id` en `elements_response()` (`fastapi_server/services/visual_elements.py`) que estampa `id = f"{indicator_id}:{sub_kind}:{anchor}"` (anchor = `time` en marker, `time1` en line/box — la vela de ORIGEN, la parte estable entre repintados) — cada router pasa su propio `indicator_id` del catálogo. Verificado que dos llamadas idénticas devuelven los mismos `id` byte a byte, y que `bb50`/`stochastic-oscillator` quedan sin `id` (no se les pasa `indicator_id`), tal como se decidió.

---

## Rearquitectura de las condiciones de la estrategia de Luis (IPDA) — `app/strategy/`

### `exist_equals` no verifica "existen iguales" — es un detector de liquidity sweep

Al revisar `strategy_conditions.py::exist_equals` con el usuario surgió la confusión de nombre: la función **no calcula** si hay altos/bajos iguales (eso ya lo hace el `SMCIndicator` antes y lo deja en `context.equal_highs`/`context.equal_lows`). Lo que hace es comprobar si el tick actual **barrió con la mecha** un nivel ya marcado como igual y si el **cierre lo recuperó** (sweep válido, se opera) o lo **rompió** (falso quiebre / continuación de tendencia, se descarta). Renombrada conceptualmente a `LiquiditySweepCondition` en la nueva arquitectura (`app/strategy/conditions.py`), sin cambiar la lógica original — solo el nombre y el encapsulamiento.

### Bug real en el gate crítico IPDA original: vetaba también los SHORTs alineados con la tendencia

`calc_strategy_score` (versión anterior a la migración) tenía este gate al principio:

```python
if context.trend == Trend.BEARISH and not equal:
    return 0, structure
```

Esto se ejecuta **antes** de calcular `is_buy`, así que vetaba CUALQUIER entrada (BUY o SELL) en tendencia BEARISH sin sweep — incluyendo los SHORTs, que según `docs/Estrategia Luis.md` (sección 5: "En contexto bajista: Prioridad a ventas; Compras solo tras barridas de liquidez") son la dirección **prioritaria** y no deberían necesitar una barrida de liquidez obligatoria. Solo los LONG contra-tendencia (sección 7) exigen el sweep.

**Fix aplicado**: `CounterTrendRequiresSweepCondition` (`app/strategy/conditions.py`), simétrica y consciente del lado — solo vetea `(BUY en BEARISH sin sweep)` o `(SELL en BULLISH sin sweep)`; si el lado está alineado con la tendencia, pasa automáticamente sin exigir sweep. Test de regresión: `test_strategy_conditions.py::TestIPDAScoreCalculator::test_aligned_sell_in_bearish_without_sweep_is_not_vetoed`.

### Arquitectura nueva: `StrategyCondition` (ABC) en vez de funciones sueltas + dict `structure` armado a mano

Decisión tomada con el usuario (estilo Django serializer fields — un field por regla, con su propio `evaluate`): cada condición de la estrategia de Luis es ahora una clase que hereda de `StrategyCondition` (`app/strategy/base.py`), con `key` (nombre estable para el dict de salida), `score`, `applies_to` (lado al que aplica, o `None` para ambos) y `required` (si falla, vetea el score total — usado solo por `CounterTrendRequiresSweepCondition`). `evaluate(market: MarketState) -> ConditionResult` recibe un objeto que empaqueta `tick`+`df`+`context` más los resultados ya calculados de condiciones anteriores en `market.results`, para que una condición pueda reusar el resultado de otra (p. ej. `OrderBlockConfluenceCondition` lee `market.results["equal"].detail` en vez de recalcular el sweep) — el orden de la lista en `build_ipda_conditions()` importa por esto.

`IPDAScoreCalculator` (`app/strategy/scoring.py`) reemplaza a `calc_strategy_score`: agrega los `ConditionResult` de la lista en un score total y un dict `structure` con las mismas claves que antes (`equal`, `order_block`, `divergence`, `stochastic_in_over_sell`, `stochastic_in_over_buy`, `bb50_entry`, `side`, `ema_value`), verificado contra los consumidores reales (`trade_journal.py:101-110`, `strategies.py`).

`strategy_conditions.py` (root) quedó solo con los helpers que no son condiciones de score: `calc_quantity`, `tick_broke_fractal`, `get_swings`, `create_entries`, `calc_take_proffit`, `calc_stop_loss`. `IPDAStrategy.__init__` (`strategies.py`) ahora recibe `conditions: List[StrategyCondition]` y construye `self.scorer = IPDAScoreCalculator(conditions)`; `backtester.py` pasa `conditions=build_ipda_conditions()` al instanciarla.

**Nota de sesión**: a mitad de esta migración el usuario cambió de rama de git y se perdió una primera versión de estos cambios (nunca se habían commiteado) que además tenía dos bugs propios introducidos por esa sesión anterior (doble conteo de `bb50_entry`, +30 en vez de +15; el gate crítico comentado por completo) — esos bugs específicos **no existían** en el código base real de `deploy_indicators_smc` (el gate estaba activo, sin comentar, y sin duplicación de `bb50_entry`). Esta entrada documenta únicamente el bug que sí estaba presente en el código commiteado: el gate asimétrico de arriba.

---

### BUG #10 (CORREGIDO): `StochasticDivergenceCondition` partía el array por la mitad — no era divergencia real

**Archivo**: `app/strategy/conditions.py:StochasticDivergenceCondition.evaluate`

**Síntoma**: la condición comparaba `min/max` de la primera mitad del buffer contra la segunda mitad. Esto no detecta divergencias reales, solo diferencias arbitrarias entre dos segmentos.

**Causa raíz**: `mid = len(k) // 2` seguido de `close.iloc[:mid].min()` vs `close.iloc[mid:].min()` — el código asumía que partir por la mitad capturaba "primer pivote" vs "segundo pivote", pero no detectaba pivotes en absoluto.

**Fix aplicado**:
- Se reemplazó por detección real de pivotes usando `pandas_luarix._core.divergence.detect_divergence(high, low, indicator, length=5)`.
- El detector identifica swing highs/lows sobre el Stochastic K con el algoritmo leg-based (`find_pivots`), luego compara pares consecutivos de pivotes del mismo tipo (low→low, high→high) contra el precio en esas mismas barras para clasificar las 4 divergencias (regular/hidden × bullish/bearish).
- Se limita a las últimas 60 velas 4h (`df.tail(60)`) para mantener relevancia reciente.
- Se eliminó la importación de `numpy` que habría sido necesaria para la implementación manual — se usa `detect_divergence` directamente.

**Verificación**: probado con datos sintéticos que contienen divergencia real (price LL + indicator HL → regular_bullish) y con datos sin divergencia (price LL + indicator LL → sin evento). También probado que el backtest end-to-end sigue funcionando.
