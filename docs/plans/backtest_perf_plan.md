# Plan de rendimiento del backtesting — 2026-07-31

> **Estado (2026-08-01):** implementados **A1** (caché de outputs fuera de la BD en backtest),
> **A2** (precarga de velas) y **A3** (resolución de proveedor / poda de particiones).
> Pendientes: A4, A5, B1, B2.
>
> A3 resultó ser además un arreglo de **corrección**, no solo de velocidad — ver §2.3.

Estudio sobre la estrategia 37 `IPDAFractals` (grafo 36, 38 nodos, 50 aristas, trigger
`on-candle` 4h). Todas las cifras están medidas, no estimadas: las de "en tu entorno" salen de
`BacktestRun.logs` de las corridas 119 y 127; las de base de datos, de `EXPLAIN ANALYZE` y
cronometraje directo contra la BD real.

---

## 1. El síntoma, cuantificado

Las tres últimas corridas de esta estrategia **fallaron**, y ninguna por un error de lógica:

| Run | Progreso alcanzado | Ritmo medido | Extrapolado a la corrida entera | Final |
|---|---|---|---|---|
| 127 | 25.96% | 10% en 12 min 35 s → **5.9 s/vela** | ~2 h 5 min | abandonada por el watchdog |
| 119 | 63.67% | 10% en 26 min 37 s → **14.7 s/vela** | ~4 h 25 min | abandonada por el watchdog |

> `Backtest abandonado: sin actividad detectada por más de 5 minutos (probablemente el worker
> se reinició a mitad de la corrida)`

El watchdog de inactividad (`backtesting/execution/staleness.py`) tiene una ventana de 5
minutos. Con 1.300 velas y un mensaje de progreso cada 1% (13 velas × 6-15 s = 80-195 s), la
corrida vive permanentemente a un factor 2-3 de dispararlo. Cualquier pico lo cruza.

**Una vela de 4h no debería costar segundos.** El trabajo real (pandas sobre ~500 filas:
Bollinger, estocástico, OB, divergencias, equal highs/lows, fractal) son decenas de
milisegundos. Todo lo demás es E/S contra una base de datos remota.

---

## 2. Inventario de lo que cuesta CADA vela

Medido para este grafo concreto:

| # | Operación | Veces por vela | Coste |
|---|---|---|---|
| 1 | `get-candles` → `get_recent_history(limit=500)` | **2** (`node_50` 1d, `node_51` 4h) | escaneo de 23 particiones, ~320k filas filtradas, 4.978 buffers, **por consulta** |
| 2 | `records(df)` sobre el resultado | 2 | ~1.000 dicts construidos |
| 3 | `run.save(update_fields=["context_data"])` | 1 | **UPDATE de un jsonb de 184 KB** |
| 4 | `bulk_upsert_candles` (`save-candle`, `node_48`) | 1 | escritura remota |
| 5 | `NodeExecutionLog.objects.bulk_create` | 1 | **35 filas** (medido: run 238 = 23.627 filas / 681 velas) |
| 6 | `_current_status()` (chequeo de pausa/cancelación) | 1 | 1 SELECT |

Nada de esto es cálculo. Es todo ida y vuelta a Supabase.

### 2.1 El blob de `context_data` — el peor por unidad

`engine.py:385-394` guarda el output de **todos** los nodos en
`run.context_data["__cached_outputs__"]` y hace `run.save()` al final de cada pasada. Medido
en la BD:

```
context_data del run 246 (backtest): 184 KB
  __cached_outputs__ ............... 201 KB (98%)
    node_50 (get-candles 1d) ....... 89 KB   <-- las 500 velas serializadas
    node_51 (get-candles 4h) ....... 89 KB   <-- las otras 500
    resto de los 36 nodos .......... ~23 KB
```

O sea: **el 98% de lo que se escribe en cada vela son las mismas velas que se acaban de leer
de esa misma base de datos.** Y se reescriben enteras 1.300 veces por corrida — ~240 MB de
JSON empujados a un Postgres remoto por backtest.

`__cached_outputs__` solo lo LEE `engine.py:133`, para `mode="single"` (el "Execute" aislado de
un nodo en el builder). **Un backtest nunca lo lee.**

### 2.2 Las particiones sin podar — el peor por frecuencia

`marketdata_candle` está particionada por `provider_symbol`, con PK
`(provider_symbol, interval_code, time)`. `get_recent_history` filtra por `symbol` a secas
cuando no recibe `provider`, y ese es exactamente el camino del backtest: `paper_runner.py`
pone `provider = None` cuando la cuenta es `PAPER` (el caso de esta estrategia, que usa el
sub-nodo `paperbroker`).

`EXPLAIN ANALYZE` de la consulta real:

| Filtro | Plan | Tiempo de servidor |
|---|---|---|
| `symbol='BTCUSDT'` (lo que se usa hoy) | Parallel Append sobre **23 particiones**, Seq Scan en la mayoría | **107 ms** |
| `provider_symbol='binance_btcusdt'` | Index Scan sobre **1** partición | **0,03 ms** |

**~3.500× de diferencia**, y se paga dos veces por vela.

> Nota sobre las cifras de reloj: cronometrando desde esta máquina el SELECT daba 5-7 s por la
> latencia del enlace a Supabase (RTT medido: 290 ms), no por el servidor. Las cifras de
> servidor de arriba son las que no dependen de mi red. La conclusión no cambia: el problema
> de fondo es **hacer estas consultas por vela**, no cuánto tarda cada una.

### 2.3 Las velas duplicadas — esto NO era un problema de rendimiento

Al ir a arreglar la poda de particiones apareció algo peor. La lectura por `symbol` sin
proveedor no solo escanea todas las particiones: **devuelve la misma vela una vez por cada
proveedor que la tenga.** Los límites de 4h/1d son de calendario, así que dos proveedores que
cubran el mismo par colisionan siempre. Medido contra la BD real:

```sql
select provider_symbol, time from marketdata_candle
where interval_code='4h' and symbol='BTCUSDT' and time <= '2026-06-01'
order by time desc limit 10;

 bitunix_btcusdt | 2026-06-01 00:00:00+00
 binance_btcusdt | 2026-06-01 00:00:00+00     <-- la misma vela, dos veces
 binance_btcusdt | 2026-05-31 20:00:00+00
 bitunix_btcusdt | 2026-05-31 20:00:00+00     <-- y otra vez
 ...

-- sobre las 500 filas que pide el nodo:
 filas | timestamps_unicos | proveedores
   500 |               250 |           2
```

O sea: **`node_50` y `node_51` recibían 500 filas que eran 250 velas, cada una duplicada e
intercalada.** Bollinger, estocástico, order blocks, divergencias, equal highs/lows — todo el
grafo estaba calculando sobre una serie doblada, y con la mitad del histórico real que pedía.

Por qué pasó desapercibido: `get_history` (lectura por rango) **sí** se protege, con
`dedupe_candles_by_time`. `get_recent_history` (lectura por cantidad) **no** — y es justo la
que usa `GetCandlesExecutor` cuando el nodo no tiene `start_date`, que es el caso de los dos
nodos de este grafo.

---

## 3. Qué hacer, por orden de impacto

Ninguna de estas medidas cambia lo que se calcula. La precisión de indicadores y estadísticas
queda idéntica — lo que se elimina es E/S redundante, no cómputo.

### A1 · No persistir `__cached_outputs__` en backtest
`engine.py:384-394`. Es el único origen del UPDATE de 184 KB por vela y en backtest nadie lo
lee. Dos niveles, compatibles entre sí:

- **Saltar el bloque entero** cuando `run.run_mode == BACKTEST`, escribiendo `context_data`
  solo si `detectors`/`variables`/`_internal` cambiaron de verdad.
- **Y** dejar de cachear payloads masivos en cualquier modo: el output de un `get-candles` con
  500 velas no tiene por qué vivir en una columna de la BD. Un tope por tamaño (o excluir la
  clave `candles`) arregla también el modo manual, donde hoy pesa 201 KB.

**Elimina:** 1 UPDATE de 184 KB por vela.

### A2 · Sacar `get-candles` del bucle — la "caja sandbox" que describes
Es exactamente tu intuición. La historia de un backtest es **estática**: no cambia entre velas,
solo cambia dónde está el corte. Hoy se vuelve a pedir entera en cada iteración.

Propuesta: cargar cada `(symbol, timeframe, provider)` **una sola vez** antes del bucle (el
runner ya hace esto para el timeframe principal con `history_df`) y que `GetCandlesExecutor`,
en modo backtest, resuelva contra ese DataFrame en memoria:

```python
df = precargado[(symbol, timeframe)]
df = df[df["date"] <= tick.open_time].tail(limit)
```

El corte `<= tick.open_time` **debe conservarse tal cual**: es lo que impide el look-ahead
bias, y hoy lo garantiza `effective_end` en el executor. Sin ese detalle la optimización
falsearía los resultados.

**Elimina:** 2 consultas remotas + 1.000 filas transferidas por vela.

### A3 · Resolver el `provider` una vez y usarlo siempre
Para que Postgres pueda podar particiones. Hoy `provider=None` significa "lo que haya
cacheado, venga de donde venga" — una decisión razonable, pero que se paga en **cada** consulta.
Resolver al arrancar la corrida qué partición tiene realmente el símbolo y pasar ese provider a
partir de ahí conserva la semántica y activa la poda.

**Efecto:** 107 ms → 0,03 ms de servidor por consulta. Beneficia también al modo en vivo y al
gráfico.

### A4 · `save-candle` no tiene sentido en backtest
`node_48` guarda, vela a vela, velas que se acaban de leer de esa misma tabla. Que
`SaveCandleExecutor` devuelva un output explícito de "omitido en backtest" (no un error, y no
un silencio) cuando `run_mode == BACKTEST`.

**Elimina:** 1 escritura remota por vela.

### A5 · Bajar el volumen de `NodeExecutionLog`
35 filas por vela → ~45.000 por corrida (la tabla entera ya pesa 38 MB). Solo alimentan el
inspector del builder. Opciones, de menos a más agresiva: escribirlas únicamente en las velas
que ya emiten progreso (misma cadencia que el WS), o solo los fallos, o acumular y volcar cada
N velas.

**Elimina:** ~34 inserts por vela.

### B1 · Cadencia de progreso por TIEMPO, no por número de velas
`paper_runner.py:239` — `progress_every = real_total_ticks // 100`. Con 1.300 velas eso es una
actualización cada 13 velas; a 6 s/vela son **80 segundos de silencio**. Por eso las
estadísticas parecen llegar solo al final.

Cambiar el criterio a "como mínimo cada N segundos" (además del 1%) hace que las métricas se
muevan de verdad en vivo, y de paso mantiene despierto al watchdog.

### B2 · El watchdog de 5 minutos
Con A1-A5 deja de dispararse solo. Pero mientras tanto es lo que mató las corridas 119 y 127,
así que conviene subir la ventana o alimentarla desde el propio bucle.

---

## 4. Lo que NO es el problema

- **El WebSocket está bien cableado, de punta a punta.** Verificado: ruta
  `ws/backtest/<run_id>/` registrada (`luarix_rest_api/routing.py`), `BacktestConsumer` maneja
  los 8 tipos de mensaje, `_send_progress` manda las ~30 métricas completas (incluidas
  `long_trades`, `short_trades`, `total_pnl`, `win_rate`) más `open_positions` con PnL no
  realizado, `useBacktestProgressSocket` los consume, `progressFromMessage` los mapea enteros y
  `LiveBacktestDashboard` ya los pinta. **No falta nada por construir**: lo que se percibe como
  "las estadísticas solo llegan al final" es el efecto de B1 (80-195 s entre mensajes) sobre una
  corrida que además muere antes de terminar.

- **Los 350 ms por nodo no frenan el backtest.** `NODE_EVENT_DRAIN_MS = 180`
  (`useBacktestProgressSocket.ts`) y los 350 ms de `execute-cascade.ts` son ritmo de
  *animación en el cliente*, aplicado a mensajes **ya recibidos**. No hay ningún `sleep` en el
  backend por nodo. El único retardo real del servidor es `get_speed(run.pk)`, que es opt-in
  (velocidad "lenta" para mirar la corrida) y vale 0 por defecto.

- **El warm-up ya está resuelto.** El bucle arranca en `warmup_count`, no en 0, y la ventana
  del primer tick real ya incluye toda la historia. Bien hecho.

- **Nodos y aristas ya están izados** fuera del bucle (`graph_nodes`/`graph_edges`). Bien
  hecho: sin eso serían ~30 queries más por vela.

---

## 5. Resultado esperado

Quitando A1-A5, lo que queda por vela es el cómputo de pandas de los ~20 nodos analíticos sobre
~500 filas, más las escrituras que sí importan (órdenes, trades). Eso es del orden de decenas
de milisegundos, no de segundos.

**De 2-4 horas a minutos**, sin tocar un solo número de los que produce el backtest.

---

## 6. Lo implementado (2026-08-01)

### A2 — precarga de velas
- `workflows/execution/types.py`: nuevo campo `ExecutionState.candle_cache`
  (`{(symbol, timeframe): DataFrame}`). `None` = sin precarga, comportamiento de siempre.
- `workflows/execution/engine.py`: `execute(..., candle_cache=None)`, mismo patrón que
  `nodes=`/`edges=`.
- `workflows/execution/nodes/database.py`: `GetCandlesExecutor._from_cache()` recorta la
  ventana en memoria. **Conserva `date <= tick.open_time`** — la protección contra look-ahead
  es exactamente la misma que aplicaba `time__lte` en la consulta. Devuelve `.copy()`: los
  nodos aguas abajo escriben columnas sobre el DataFrame que reciben, y una vista de la caché
  compartida se contaminaría entre velas y entre nodos.
- `backtesting/execution/paper_runner.py`: `_preload_candle_cache()` carga cada
  `(symbol, timeframe)` de `compile_result.needs` una sola vez, en el rango
  `[fetch_start, run_end]` (warm-up incluido). Si una precarga falla, ese nodo vuelve al camino
  de BD: lento, pero correcto.

### A3 — resolución de proveedor
- `marketdata/services.py`: `resolve_cached_provider(symbol, timeframe)` — devuelve el
  proveedor con más velas para ese par/timeframe (determinista: desempata alfabéticamente),
  cacheado en proceso con `lru_cache`. Tras un backfill que estrene un proveedor nuevo,
  `resolve_cached_provider.cache_clear()`.
- `get_recent_history()` lo usa cuando no recibe `provider`. Esto arregla las velas duplicadas
  de §2.3 en **todos** sus llamadores, no solo en el backtest: dentro de una sola partición
  `(provider_symbol, interval_code, time)` es la PK, así que los duplicados son imposibles por
  construcción. `DISTINCT ON` no servía acá (exige ordenar ascendente por la columna distinta,
  y esta función necesita las ÚLTIMAS `limit` filas).

### Verificación
- Equivalencia del recorte en memoria contra la semántica de la BD: **24 combinaciones**
  (`i` ∈ {0, 1, 250, 499, 500, 999} × `limit` ∈ {1, 50, 500, 5000}, con y sin `start_date`),
  todas idénticas. Comprobado también que la ventana nunca incluye una vela posterior al tick
  y que escribir sobre ella no toca la caché.
- Tests añadidos en `workflows/tests/test_database.py::GetCandlesPreloadedCacheTests` (8).
  **Sin correr**: esta máquina no tiene `psql_partition` ni una versión de Django con
  `CompositePrimaryKey` (5.2+). Correr con:
  `python -m pytest workflows/tests/test_database.py`

### Qué falta medir
El efecto real sobre una corrida completa. Lo esperable es que la vela baje de 6-15 s a
decenas de ms una vez que A1 (el UPDATE de 184 KB) también esté hecho — mientras A1 siga
pendiente, ese UPDATE queda como el coste dominante por vela.

---

## 7. A1 implementado (2026-08-01)

### El diseño, y por qué NO fue "no guardar el caché"

La idea inicial era saltarse el bloque de cacheo en backtest. **No se puede**: el motor
siembra `state.node_outputs` con ese caché en TODOS los modos (`engine.py`, "Pre-load cached
outputs into state (all modes)"), y hay comportamiento que depende de ello --
`MergeExecutor` compara `produced_at` contra `pass_time` para distinguir "esto llegó en esta
pasada" de "esto es un resto de la anterior", y un `{{ $node["x"].json.y }}` cuyo nodo no
corrió en esta pasada resuelve contra el valor cacheado. Vaciarlo habría cambiado resultados.

Lo que se hizo en cambio: **mover DÓNDE vive, no QUÉ contiene.** En backtest la corrida entera
comparte un solo objeto `WorkflowRun` en memoria (`PaperBacktestRunner.workflow_run`, pasado a
cada `engine.execute()`), así que un diccionario en RAM cumple exactamente la misma función
entre velas. Fuera de backtest sigue en `context_data`, porque ahí sí hace falta: cada
"Execute" del builder llega en un request HTTP distinto y necesita releerlo de la BD.

- `engine.py`: `_cached_outputs_for_read()` / `_cached_outputs_for_write()`. Una sola rama por
  `run_mode`, con `getattr` defensivo para no romper los tests que construyen runs falsos.
- Ningún otro archivo cambia. Como el caché deja de estar en `context_data`, **todos** los
  `run.save(update_fields=["context_data"])` del backtest se abaratan solos, incluidos los de
  `execution_report_bridge.py` que disparan en cada fill.

### Efecto medido sobre el payload

`context_data` de un run de backtest, por clave (medido en la BD real, run 246):

| clave | antes | después |
|---|---|---|
| `__cached_outputs__` | 182 KB | — (en memoria) |
| `__cached_outputs_produced_at__` | 1.371 B | — (en memoria) |
| `_internal` | 412 B | 412 B |
| **total del UPDATE por vela** | **184 KB** | **~0,4 KB** |

Unos **450× menos** por escritura, ~1.300 veces por corrida.

### Efecto colateral, favorable

`Trade.signal_snapshot` se construye con `dict(self.workflow_run.context_data)`
(`paper_runner.py`), así que hasta ahora cada trade guardaba también su copia del volcado.
Medido: **4.255 filas de `backtesting_trade` contienen `__cached_outputs__`**, 5,5 MB en total.
Los nuevos trades ya no lo llevan. Nadie lo leía -- `context.py` ya lo trataba como interno del
motor y lo excluía explícitamente de lo que se expone al usuario.

### Alcance

Solo backtest, como se pidió. Live, draft, "Execute", "Execute Cascade" y "Execute up to"
recorren exactamente la misma rama de código que antes, con el mismo contenido en
`context_data`. Tests en `workflows/tests/test_cached_outputs_scope.py` (10), la mitad de ellos
dedicados precisamente a fijar que los modos no-backtest no cambiaron.

**Sin correr en esta máquina** (falta `psql_partition`, y el Django instalado es anterior a 5.2
/ `CompositePrimaryKey`). Correr con:
`python -m pytest workflows/tests/test_cached_outputs_scope.py workflows/tests/test_database.py workflows/tests/test_execute_modes.py`

### Lo que deliberadamente NO se hizo

El plan original proponía además dejar de cachear payloads masivos **en cualquier modo** (hoy
un run manual guarda 201 KB por el mismo motivo). Queda fuera a propósito: cambiaría el
comportamiento de live/draft, y el encargo era no tocarlos. Si algún día se quiere, el sitio es
el mismo par de helpers.

---

## 8. Los duplicados: qué se arregló y qué sigue igual

**La BD NO cambió.** A3 arregló cómo se LEE, no los datos. Las dos particiones siguen ahí:

| timeframe | partición | velas | rango |
|---|---|---|---|
| 4h | `bitunix_btcusdt` | 19.585 | 2017-08-17 → 2026-07-27 |
| 4h | `binance_btcusdt` | 19.583 | 2017-08-17 → 2026-07-27 |
| 1d | `binance_btcusdt` | 3.270 | 2017-08-17 → 2026-07-30 |
| 1d | `bitunix_btcusdt` | 3.267 | 2017-08-17 → 2026-07-27 |

**Y son la misma información.** Comparadas las 19.583 velas de 4h que comparten: el `close`
coincide en **las 19.583**, diferencia máxima 0,00. O sea, `bitunix_btcusdt` es una copia del
backfill de binance, no una segunda fuente con precios propios -- exactamente el escenario que
el docstring de `dedupe_candles_by_time` ya sospechaba.

Consecuencia práctica: **los valores nunca estuvieron mal; el daño era el doblado** (cada vela
dos veces, y por tanto la mitad del histórico real en un `limit=500`).

`resolve_cached_provider` elegirá `bitunix_btcusdt` para 4h y `binance_btcusdt` para 1d (el que
más velas tiene en cada caso). Que no sea el mismo proveedor en los dos timeframes es
irrelevante aquí, porque los números son idénticos; el criterio "más velas" maximiza cobertura.

**No hace falta borrar nada.** Si se quisiera recuperar espacio, la partición redundante se
puede tirar -- pero es destructivo y no es necesario para que el backtest sea correcto.

---

## 9. Por qué el backtest rápido dejó de TERMINAR (2026-08-01)

Con A1-A3 la corrida 129 (894 velas) computó bien y rápido... y murió al final, en
`_build_and_save_logs`, con `psycopg2.errors.QueryCanceled: statement timeout`. La pestaña del
navegador se caía en paralelo. **Dos fallos distintos con la misma raíz: A5 (el volumen de
`NodeExecutionLog`), que había quedado pendiente y pasó a ser el cuello de botella.**

### 9.1 El backend: 87 MB en una sola consulta

Medido sobre el run 248 (el `WorkflowRun` del backtest 129):

| nodo | filas | `output` acumulado | media/fila |
|---|---|---|---|
| `get-candles` | 1.764 | **85 MB** | 50 kB |
| `if` | 4.146 | 465 kB | 115 B |
| resto | ~23.400 | ~1 MB | ~150 B |
| **total** | **29.346** | **87 MB** | |

`curate_and_append_logs` se traía las 29.346 filas **con su `output`** en un único queryset
materializado. 87 MB por un enlace remoto → `statement timeout`.

Lo absurdo: el único consumidor de ese `output` es `summarize_log_entry`, que para
`get-candles` no tiene plantilla propia y acaba en `_compact()`... que **trunca a 240
caracteres**. Se guardaban 50 kB por fila para imprimir 240 caracteres.

### 9.2 El navegador: 23.611 entradas y outputs crudos por WebSocket

Dos causas sumadas:

1. `curate_and_append_logs` generaba **23.611 entradas**, todas a un JSONField y **una por una
   al WebSocket** (`broadcast_workflow_run_event` en bucle).
2. `_send_node_events` mandaba el `output` **crudo** de cada nodo. Un `get-candles` son ~50 kB,
   y `useRunStore` los acumulaba **sin ningún tope** (`nodeEvents: [...s.nodeEvents, event]`,
   que además reconstruye el array entero en cada evento: coste cuadrático). Con el backtest
   lento esto nunca se notó; ya rápido, la pestaña se muere.

### 9.3 Arreglos

**Backend** (`log_utils.shrink_output_for_log`, solo backtest):
recorta el `output` conservando la FORMA — un dict sigue siendo un dict con sus claves, y solo
las listas de más de 5 elementos se sustituyen por `<N elementos omitidos>`. Importa conservar
la forma porque `summarize_log_entry` lee claves concretas por tipo de nodo (`side`, `price`,
`exchange_order_id`...) para narrar la línea; aplanar a string habría roto esas narraciones.
Aplicado en `engine._log_output` (persistencia) y en `paper_runner._send_node_events` (WS).

**Backend** (`curate_and_append_logs`, todos los modos, puramente defensivo):
`.iterator(chunk_size=500)` en vez de materializar todo; tope de `MAX_CURATED_ENTRIES = 2000`
entradas curadas (**los fallos nunca se recortan**); y si el lote supera
`MAX_BROADCAST_ENTRIES = 200` no se emite entrada por entrada al WS — se lee por REST al
recargar, que es donde ya está guardado. Cuando se recorta, se añade una línea que dice cuántas
entradas se omitieron y por qué: un log que se recorta en silencio miente sobre lo que hizo la
corrida.

**Frontend** (`lib/run-store.ts`): techos en las cinco listas que crecían sin límite —
`nodeEvents` (500), `log` (1000), `serverLogs` (2000), `liveTrades` (2000),
`positionsOpened`/`ordersCancelled` (2000). Se recorta por el principio (lo viejo es lo que
deja de importar). `equitySeries` NO se recorta: es una curva y perdería su forma.

### 9.4 Deuda que queda en la BD

`workflows_nodeexecutionlog` tiene hoy **112.537 filas / 104 MB** de corridas que murieron
antes de curar (el `DELETE` solo ocurre al final de una curación exitosa). No estorba a las
corridas nuevas — todo se filtra por `run_id` — pero no se limpia solo. Los peores:

| run | modo | estado | filas | `output` |
|---|---|---|---|---|
| 247 | backtest | success | 41.736 | 131 MB |
| 248 | backtest | success | 29.346 | 87 MB |
| 238 | backtest | running | 23.627 | 119 MB |
| 246 | backtest | running | 11.029 | 55 MB |

Borrarlas es seguro pero destructivo, así que queda como decisión del usuario:
`NodeExecutionLog.objects.filter(run__run_mode="backtest").delete()`, o acotado a esos ids.

---

## 10. Fuente de datos elegible en el backtest (2026-08-01)

Petición: poder correr un backtest sobre cualquier par, con la estrategia siguiendo en
`paperbroker`, y que las velas que falten se completen **hasta hoy** desde una fuente elegida
en el formulario de lanzamiento.

### El nudo: ejecutar y leer datos no son lo mismo

`enumerate_candle_needs` resolvía la cuenta de la necesidad del `on-candle` mirando SOLO el
sub-nodo Broker del grafo. Ese sub-nodo dice con qué se **ejecutan** las órdenes — y en un
backtest lo normal es `paperbroker`, porque las órdenes deben ir al simulador. Resultado: un
grafo bien configurado no tenía forma de descargar nada y el backtest moría con
"no hay un broker real conectado que pueda completarlas".

`_data_account_for_backtest(mode, account, override)` separa las dos cosas: en BACKTEST, si la
cuenta del grafo es PAPER o no hay ninguna, manda la fuente de datos del `BacktestRun`. **No al
revés**: un sub-nodo Broker REAL cableado en el grafo sigue ganando sobre el selector — si
alguien puso Bitunix en su On Candle, sus velas salen de Bitunix. Fuera de backtest no cambia
nada: en vivo la cuenta del grafo es la única fuente legítima.

### Frontend

`backtest-config-form.tsx` gana un selector **Data source**:

- *Only cached candles (no download)* — el comportamiento de siempre (cuenta PAPER): solo lee
  lo que ya está en la base, y falla si falta algo del rango.
- Cualquier cuenta real activa — descarga lo que falte hasta hoy antes de correr.

Las cuentas PAPER no se listan como fuente: no tienen de dónde descargar, y la primera opción
ya cubre ese caso diciéndolo con claridad.

`BacktestLaunchParams.dataSourceAccountId` lo lleva hasta `launchBacktest`. Antes
`useBacktestRun` mandaba siempre `ensurePaperBrokerAccount().id`, sin selector posible.

### Duplicados

No hacía falta tocar nada: `bulk_upsert_candles` ya hace un SELECT de los `time` existentes
para `(provider, symbol, timeframe)` e inserta solo los que faltan — nunca reescribe una vela
cerrada que ya coincide.

Lo que sí importa es que la lectura y la escritura usen el MISMO proveedor: con una fuente real
elegida, `need.provider` es concreto (`"bitunix"`), así que `get_history`, la precarga y el
upsert trabajan todos sobre la misma partición. El caso ambiguo —`provider=None`, que escanea
todas las particiones y devuelve la misma vela una vez por proveedor— solo aparece con la
opción "solo cacheado", y ahí lo resuelve `resolve_cached_provider` (ver §2.3).

### Spot vs futuros

Decisión del usuario: **futuros**. Es lo que opera, es la única fuente de Bitunix con histórico
paginable, y la diferencia de precio con spot es despreciable para lo que se está midiendo.

### Tests

`workflows/tests/test_compile.py::DataAccountForBacktestTests` (5), incluido el caso de que un
broker real del grafo NO sea pisado por el selector y el de que fuera de backtest no cambie
nada. Sin correr en esta máquina (falta `psql_partition`).
