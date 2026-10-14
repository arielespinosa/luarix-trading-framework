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

---

## REGLA PERMANENTE — los logs llevan DETALLES, nunca "ok / ejecutado / colocada"

**Pedido explícito y repetido del usuario (2026-07-30). No revertir esto.**

Un renglón de log existe para responder *qué pasó, con qué números*. Un log que dice
"Orden limit order colocada", "ejecutado", "ok" o "todo bien" **no sirve** y se considera
una regresión, aunque el nodo haya funcionado. Si el `output` del nodo tiene los datos,
el log los imprime. Si algo falla, el log imprime el motivo REAL, no un genérico.

Sitios que implementan esta regla (no romperlos):

- **`workflows/execution/log_utils.py::summarize_log_entry`** — narra cada `output` de nodo
  para `Strategy.logs` / `BacktestRun.logs` (tab **Logs**). La rama
  `market-order`/`limit-order` devolvía literalmente `f"Orden {tipo} colocada"` teniendo
  delante `{exchange_order_id, quantity, side, price, market, symbol}`. Regresión real:
  antes se veía el `id` de la orden y dejó de verse. Ahora imprime
  `limit order: LTCUSDT BUY qty=2.2 @ 44.99 (futures) — id=1`.
  Con eso se distingue de un vistazo si la orden salió al exchange o al simulador
  (`market`) y con qué tamaño — lo que el texto genérico hacía imposible.

- **`lib/backtest/node-event-helpers.ts::describeNodeOutput`** (repo `luarix-web-client`) —
  narra el tab **Output**. Devolvía `"Failed to execute"` a secas para todo nodo fallado.
  Ahora acepta el `error` del backend y devuelve `Failed — <motivo real>`.

- **`lib/execute-cascade.ts`** (repo `luarix-web-client`) — Execute / Execute Up To.
  El backend YA manda el motivo (`node_execution.py`: `{"status":"failed","error": ...}`),
  pero el frontend solo lo leía para `skipped` y lo descartaba para `failed`. Ahora lo
  propaga tanto al log como al `NodeStreamEvent` (`error?: string | null`).

Corolario para código nuevo: antes de escribir una plantilla de log fija, mirar qué campos
trae el `output` del executor. Si el mensaje se puede escribir sin leer el `output`, está mal.

### Nota relacionada (misma sesión, distinto síntoma)

`curate_and_append_logs` filtra con `elif log.output:` — todo nodo cuyo output sea *falsy*
**nunca llega al tab Logs**. Alcance exacto, verificado:

- El nodo `if` **sí** aparece siempre: devuelve un dict
  `{"result", "logic", "conditions", "upstream"}` (`flow_control.py:79`), que es truthy
  incluso con `result: false`. No es el caso afectado.
- Los afectados son los nodos con **compuerta cerrada**, que devuelven `output=None`, y los
  que devuelven un escalar falsy (`False`, `0.0`). `summarize_log_entry` incluso tiene una
  rama `if output is None: -> "no disparó (sin salida)"` que desde `curate_and_append_logs`
  es **código muerto** (solo la alcanza `viewsets/manual_run.py:122`).

Si se quiere ver esos casos en Logs, cambiar el filtro a `log.output is not None`
(o a `log.status == SUCCESS`), no volver a tocar la narración. El tab **Output** no filtra
y ya los muestra todos.

---

## GRAVE — el take-profit abría un CORTO real en Bitunix futuros (2026-07-30) — ARREGLADO

Estrategia LONG, nodo `limit-order` LONG, y en el exchange apareció un corto de LTC.
Evidencia (Trade 1972, run 231, cuenta 16 en modo HEDGE):

```
entry        BUY  LIMIT 44.92    exch_id=2082852993787334656   <- long correcto
take_profit  SELL LIMIT 45.3692  exch_id=2082854548489949184   <- esto abrió el corto
```

**Causa raíz.** `position_manager.open_independent_trade` coloca el TP/SL como órdenes
normales del lado opuesto, y `BitunixFuturesClient.place_order` ponía `tradeSide="OPEN"`
FIJO a toda orden en modo HEDGE. Un `SELL` + `OPEN` en hedge **no cierra el largo: abre un
corto independiente**. El comentario del código asumía que las salidas iban por otra vía;
no era cierto, pasan por el mismo `place_order`. En ONE_WAY el neteo del exchange lo tapaba,
por eso nunca se vio antes.

**Segundo bug del mismo camino.** El SL se mandaba con `orderType="STOP_LOSS_LIMIT"` (un tipo
de Binance). Futuros de Bitunix **no tiene tipos de stop**: `code=10008 ... alternative value
["ALL","LIMIT","MARKET"]`. O sea que el stop-loss **nunca se colocaba** — la posición quedaba
abierta y sin protección, y el traceback no lo decía en ninguna parte.

### Contrato real de la API (verificado con símbolo inválido, sin colocar nada)

Un símbolo inválido se rechaza con `300105 System error` DESPUÉS de validar el cuerpo, así que
sirve para descubrir campos sin riesgo. Un campo mal puesto devuelve `10008` nombrándolo.

| Campo | Valores aceptados |
|---|---|
| `tradeSide` | exactamente `["OPEN","CLOSE"]` (en minúsculas lo rechaza) |
| `orderType` | `["ALL","LIMIT","MARKET"]` — `ALL` es filtro de consulta, no colocable |
| `tpPrice`/`tpStopType`, `slPrice`/`slStopType` | aceptados DENTRO de `place_order` |
| `/api/v1/futures/tpsl/place_order` | existe (`30006` pide al menos TP o SL) |
| `/api/v1/futures/tpsl/position/place_order` | existe, requiere `positionId` (`30004`) |

### Solución aplicada — TP/SL adjuntos a la entrada

Decisión del usuario: la protección viaja DENTRO de la orden de entrada. Es atómico —
la posición nunca llega a existir sin stop — y elimina las dos órdenes sueltas del lado
contrario, que eran la fuente del corto.

- `app/core/models/orders.py` — `OrderRequest` gana `tp_price`, `sl_price`, `reduce_only`.
- `app/brokers/bitunix_futures.py::place_order` — manda `tpPrice`/`slPrice`, mapea
  `reduce_only` a `tradeSide="CLOSE"`, y **rechaza en local** cualquier `orderType` no
  colocable con el motivo explícito, en vez de dejar que la API devuelva un `10008` opaco.
- `nodes/execution.py` — `_attached_exit_levels()` resuelve los niveles ANTES de colocar.
  Clave: `_build_exit_plan` es **pura** (`nodo`, `state`), así que el nodo de orden puede
  construir los planes de sus nodos `stop-loss`/`take-profit` aguas abajo sin que hayan
  corrido todavía y sin reordenar el motor. El nivel se ancla al precio LÍMITE de la entrada
  (que es a lo que va a llenar), no al cierre de la vela.
- `position_manager.create_pending_trade` — persiste los niveles y marca
  `metadata["exits_attached"]`.
- `execution_report_bridge._handle_entry_fill` — si `exits_attached`, NO coloca nada al llenar.
- `position_manager.open_independent_trade` — defensa en profundidad: sus dos patas ahora van
  con `reduce_only=True`, así que aunque esa ruta se ejecute contra un broker real, cierra.

Solo afecta al camino de broker REAL en futuros. PaperBroker, backtest y spot, intactos.

### Auditoría de Binance futuros (pedida en la misma sesión)

`BinanceBroker` **no tiene camino de futuros en absoluto**: `place_order` llama a
`create_order` (el endpoint SPOT de python-binance), no existe ninguna llamada
`futures_*`, y `_build_order_payload` **nunca mira `order.market`**. Consecuencia: un grafo
con un sub-nodo Binance en "futures" coloca la orden en **SPOT**, en silencio. No es el mismo
bug que el de Bitunix, pero es de la misma familia (el selector `market` no llega a la
colocación) y hay que arreglarlo antes de operar futuros en Binance. **Pendiente.**

### Secuela — `10002 Parameter error`: el tracker reconciliaba órdenes de PAPEL contra el exchange

Tras el arreglo anterior apareció un error distinto en `run_live_market_feeds`. No era una
regresión: era un **segundo bug independiente** que el primero tapaba.

Cadena completa, reconstruida sobre datos reales (Trade 1974, run 233, grafo 40):

1. `dispatch_manual` (el botón "Run" del builder) **reutiliza el `active_run` del grafo LIVE**
   (`run = graph.active_run or engine.start_run(MANUAL)`) y llama a `engine.execute(...)`
   **sin `allow_real_broker=True`** — a diferencia de `dispatch_candle`, que sí lo pasa.
   Resultado: la orden va al `PaperBroker`, pero la fila `Trade`/`Order` queda dentro del run
   EN VIVO, con `exchange_order_id="1"` (el contador del simulador).
2. `order_tracker.poll_graph` reconcilia contra el broker REAL **todas** las órdenes vivas del
   run, sin distinguir de dónde salieron.
3. Bitunix responde "no encuentro la orden 1". El tracker interpreta eso como **LLENADA** —
   correcto para una orden real (los endpoints de pendientes solo listan vivas), catastrófico
   para una de papel.
4. `handle_execution_report` intenta colocar el TP/SL **reales** de una posición que no existe.
   Con `reduce_only=True` eso es un `tradeSide="CLOSE"` sin posición que cerrar → `10002`.

Verificado además que la ruta en vivo SÍ es real: para `node_11`, `_execution_broker` con
`allow_real_broker=True` devuelve `BitunixBroker/futures`. O sea que un grafo en vivo mezcla
los dos mundos en el mismo `WorkflowRun` según qué lo dispare.

**Nota sobre el sondeo de la API**: la sonda con símbolo inválido NO detectó que un
`tradeSide="CLOSE"` necesita `positionId` — el rechazo por símbolo (`300105`) ocurre antes.
Esa técnica valida la FORMA del cuerpo, no las precondiciones de negocio. Tenerlo en cuenta
al usarla.

**Arreglo:** `create_pending_trade` ahora graba `metadata["venue"]` (`"real"`/`"paper"`),
resuelto por `nodes/execution.py::_venue_of()` a partir del TIPO del broker que recibió la
orden (lista blanca explícita `_REAL_BROKER_TYPES`; lo desconocido cae a `"paper"`, que es el
lado seguro). `order_tracker.poll_graph` filtra con `venue == "real"` — los Trades anteriores
a esta marca no lo tienen y quedan excluidos, que es justo lo que se quiere.

**Pendiente (no arreglado):** `dispatch_manual` y `dispatch_on_start` siguen colocando contra
el simulador aunque el grafo esté LIVE. Ya no rompe nada, pero es confuso: darle a "Run" en un
grafo en vivo no opera de verdad. Decidir si deben heredar `allow_real_broker` del estado del
grafo o si deben crear su propio run separado en vez de reutilizar el `active_run`.

---

## GRAVE — TP y SL invertidos en la rama SHORT de un grafo (2026-07-30) — ARREGLADO

Un grafo con dos ramas long/short hechas con nodos `if` (el patrón normal) calculaba el
TP/SL de la rama CORTA como si fuera larga. Caso real: entrada `SELL` a 45.30 →
take-profit en **45.53** (por encima de la entrada, o sea en pérdida garantizada) y
stop-loss en **44.85** (por debajo, donde debería estar el objetivo). Los dos al revés.

**Causa raíz.** `_build_exit_plan` decidía la dirección con
`is_buy = resolve_trade_side(state) == "BUY"`. `resolve_trade_side` responde a nivel de
PASADA, no de rama: solo mira nodos `entry-condition`, y sin ninguno (el caso de este grafo,
que usa `if`) cae a `strategy.side`, que es estático. Las dos ramas recibían el mismo `BUY`.

**Arreglo.** `_upstream_order_side(node, state)` recorre las aristas de ENTRADA en anchura
hasta el `limit-order`/`market-order` que este TP/SL protege y lee el `side` REAL de su
output en esta pasada. `_build_exit_plan` lo prefiere sobre `resolve_trade_side`, que queda
solo como fallback. Se recorre en anchura porque el cableado normal encadena
`limit-order -> take-profit -> stop-loss`: el SL llega a su orden a dos saltos.

`_build_exit_plan` acepta además `is_buy` explícito, que le pasa `_attached_exit_levels`:
esa ruta construye los planes DESDE el nodo de orden, antes de que la orden haya guardado su
`output`, así que ahí `_upstream_order_side` no encontraría nada y caería al lado estático.

Verificado sobre el grafo 40: `node_21`/`node_22` detectan `SELL` desde `node_20`, y una
entrada short a 45.30 da **TP 45.0735 / SL 45.7530** (`TP < entrada < SL`).

---

## Binance USDT-M Futures — camino implementado, SIN PROBAR contra la API

`BinanceBroker` no tenía camino de futuros: `place_order` llamaba siempre a `create_order`
(endpoint de SPOT de python-binance) y `_build_order_payload` no miraba `order.market`. Un
grafo con el sub-nodo Binance en "futures" colocaba en **spot**, en silencio.

Implementado:

- `place_order` enruta a `_place_futures_order` cuando `order.market == "futures"`.
- `_futures_symbol_filters` lee `futures_exchange_info()` — **no** se puede reusar el de spot:
  el mismo par tiene `stepSize`/`tickSize` distintos en cada mercado, y usar los de spot da un
  `-1111` de precisión imposible de diagnosticar desde el log. Se guardan como STRING, igual
  que en spot, porque `_round_to_step` usa `Decimal`.
- TP/SL: Binance **no** admite adjuntarlos a la entrada (a diferencia de Bitunix). Se colocan
  acto seguido como `TAKE_PROFIT_MARKET` y `STOP_MARKET` del lado contrario, con
  `closePosition="true"` — cierran la posición entera al dispararse y, por construcción, no
  pueden abrir nada. `reduce_only` se mapea a `reduceOnly`.
- `_supports_attached_exits` incluye ahora `BinanceBroker`: para el motor los dos brokers son
  "esta orden sale protegida", aunque por dentro lo resuelvan distinto.

Probado con un cliente falso — entrada SELL LIMIT 45.30 produce:
```
LIMIT               SELL qty=0.083 price=45.30 timeInForce=GTC
TAKE_PROFIT_MARKET  BUY  stopPrice=45.07 closePosition=true
STOP_MARKET         BUY  stopPrice=45.75 closePosition=true
```

⚠ **PENDIENTE DE VALIDAR CONTRA LA API REAL** (restricción geográfica en la cuenta
disponible). La forma de las llamadas sale de la documentación de USDT-M Futures y de la
firma de `python-binance`, no de una respuesta real. Además, en modo COBERTURA Binance exige
`positionSide` en vez de `reduceOnly`, y este broker todavía no lee el modo de la cuenta —
hay que resolverlo antes de operar en hedge.

---

## Aclaración del usuario sobre los modos de ejecución (2026-07-30)

Regla de producto, no un bug:

- **"Run"** (`dispatch_manual`) es una verificación del grafo completo y **siempre es
  simulado**. Que coloque contra el `PaperBroker` es lo correcto y NO hay que cambiarlo.
  Queda anulado el "pendiente" que esta misma sesión había anotado sobre hacerle heredar
  `allow_real_broker`.
- **"Execute Up To"** es lo único que puede tirar contra el broker real, y solo con su
  interruptor "Use real broker" encendido. Sin él, también va simulado.
- **El despliegue en vivo** (`dispatch_candle`) siempre opera real.

Corolario: que un run en vivo contenga órdenes de papel es NORMAL y esperado. Por eso el
filtro `metadata["venue"] == "real"` de `order_tracker.poll_graph` no es un parche, es la
pieza que hace que los dos mundos puedan convivir en el mismo `WorkflowRun`.

---

## No-bug: 3 órdenes abiertas con un IF que decía "0 entradas" (2026-07-30)

Síntoma: en vivo, `node_20` (limit-order de la rama corta) colocó una orden en CADA vela
aunque su `node_25` (if) diera `False` — 3 shorts en 15 minutos.

**No era del motor.** `_all_gates_open` ya exige TODAS las compuertas abiertas (AND). El
problema estaba en el CABLEADO, y se ve comparando las dos ramas del mismo grafo:

```
node_20 (limit-order)  gate_ports={'in'}
    <- node_1  (on-candle)  out  -> in         es_gate=True   <- lo dispara la vela
    <- node_25 (if)         true -> structure  es_gate=False  <- el IF no controla nada

node_11 (limit-order)  gate_ports={'in'}      [correcto]
    <- node_1  (on-candle)  out  -> structure  es_gate=False
    <- node_23 (if)         true -> in         es_gate=True
```

Las dos aristas de `node_20` estaban intercambiadas: el trigger entró al puerto de COMPUERTA
(`in`) y el IF al de DATOS (`structure`), que `gate_port_ids` excluye del gating a propósito.
Un `on-candle` dispara siempre, así que el nodo disparaba siempre. Se arregla en el grafo,
no en el código.

**Idea de mejora (no implementada, requiere decisión):** `validate_graph_health` podría avisar
cuando la ÚNICA arista de compuerta de un nodo de orden viene de un trigger, sin ningún
condicional en el camino. Es un cableado casi siempre no intencionado y hoy no lo detecta nada.

**Efecto colateral que esto provocó:** las 3 entradas eran del mismo símbolo y lado, y en modo
HEDGE Bitunix las FUSIONA en una sola posición con precio de entrada promedio. Cada orden
llevaba su propio `tpPrice`/`slPrice` (correctos y verificados en BD: 45.42→45.1929/45.8742,
45.39→45.16305/45.8439, 45.38→45.1531/45.8338), pero el TP/SL de la posición FUSIONADA no
tiene por qué ser el de ninguna de ellas. Es decir: abrir varias posiciones del mismo lado
hace que los niveles adjuntos dejen de significar lo que se calculó. Una razón más para que el
gating funcione.

---

## Bug de UI: claves duplicadas en el tab Logs — ARREGLADO

React avisaba `Encountered two children with the same key` (ids de 32 hex) desde
`builder-info-panel.tsx` → `ServerLogPanel`.

Causa: `run-store.ts::hydrateServerLogs` calculaba el set `seen` UNA vez sobre lo que ya
había en el store y filtraba `entries` contra él — pero `entries` puede traer duplicados
dentro de sí mismo. Y los trae: `log_utils.py::append_validation_logs` genera ids ESTABLES
con `uuid5` sobre el contenido, y solo deduplica contra las últimas
`VALIDATION_DEDUP_WINDOW` (50) entradas de `Strategy.logs`. Un aviso de validación sin
resolver reaparece con el MISMO id en cuanto se aleja de esa ventana, y al hidratar los dos
entraban al array.

Arreglo: `seen` se alimenta con cada id aceptado dentro del propio bucle. No se tocó el
backend — `Strategy.logs` es un histórico append-only y que contenga el mismo aviso dos veces
en momentos distintos es legítimo.

---

## Operaciones reales de una estrategia: dónde viven y por qué no se veían — 2026-07-31

Síntoma reportado: `/strategy/<id>/executions` y el bloque "Recent Executions" del resumen
mostraban datos estáticos, y el tab **Operations** del builder decía siempre
`No closed operations yet` aunque en BD había operaciones (canceladas, de pruebas contra el
broker con "Execute up to" + interruptor de broker real).

### Qué tabla es la buena

Hay TRES cosas que se llaman "trade" y no son la misma:

| Modelo | Qué es | Vive mientras |
|---|---|---|
| `backtesting.Trade` | operación VIRTUAL de un backtest | siempre, por corrida de backtest |
| `WorkflowRun.pending_orders/open_positions/closed_trades` | snapshot JSON del `PaperBroker` del run activo (`operations_snapshot.py`) | dura lo que dura el `active_run`; se sobreescribe entero cada vela |
| `workflows.models.trade.Trade` + `Order` | la orden REAL que un nodo colocó | persistida, sobrevive a stop/redeploy/reinicio |

La fuente para "las operaciones de esta estrategia" es la tercera. La escribe
`nodes/execution.py::_record_entry` en el momento de COLOCAR la orden (en todos los modos,
no solo `order_mode="independent"`), y lleva `metadata.venue` = `"real"` | `"paper"` para
distinguir lo que salió al exchange de lo que recibió el simulador.

El backtest se excluye por `workflow_run.run_mode != "backtest"`, no por heurística.

### Por qué el estado se quedaba en NEW

Los brokers reales no empujan cambios de estado: Bitunix no tiene stream de usuario y el
`start_user_socket` de Binance está comentado (ver el docstring de `order_tracker.py`). El
único que preguntaba era el worker `run_live_market_feeds`, y ese solo mira grafos en estado
LIVE. Una orden colocada desde el builder y cancelada A MANO en el exchange se quedaba en
`NEW` en la BD para siempre.

De ahí el endpoint `POST /api/v1/workflows/strategies/<id>/trades/resync/`
(`order_tracker.resync_strategy`), que reconcilia bajo demanda sin exigir que el grafo esté
LIVE y recorre TODOS los runs no-backtest de la estrategia, no solo `active_run`.

⚠ **No es de solo lectura.** Reutiliza `_reconcile_order`, así que una entrada que el
exchange reporte como FILLED pasa por `handle_execution_report` y eso COLOCA el TP/SL reales,
igual que haría el worker. Es deliberado (una posición abierta y desprotegida es peor que
unas salidas colocadas tarde), pero significa que el botón "Re-sync broker" del frontend es
una acción de escritura y nunca debe ponerse en un `refetchInterval`.

### Trampa: a qué cuenta se le pregunta

`order_tracker.real_broker_account_for_graph(graph, node=None)` resuelve, en este orden: el
sub-nodo Broker del nodo que colocó la orden (`Trade.entry_node`) → el de cualquier On Candle
→ `graph.data_broker_account`. El primer paso es nuevo y es el que hace funcionar el patrón
"Execute up to" del builder, donde el broker va cableado al nodo de orden y el On Candle
puede no tener ninguno.

Un sub-nodo `paperbroker` en el nodo de entrada CORTA la búsqueda y devuelve `None`: seguir
buscando acabaría preguntándole a Bitunix por la orden `"1"` del PaperBroker, que responde
"no la encuentro" y `_reconcile_order` lee como LLENADA — el mismo `10002 Parameter error`
de más arriba, pero ahora disparado desde un botón.

### Lo que el snapshot en vivo sigue siendo el único en saber

La ENTRADA sí se escribe en los dos modos: `_handle_entry_fill` llama a
`position_manager.mark_entry_filled` siempre (pasa a ACTIVE con el `entry_price` real), y con
OCO nativo además guarda `tp_price`/`sl_price` y el `oco_list_id` en metadata.

La SALIDA no. En `order_mode="oco"` (el camino por defecto/legacy),
`_handle_oco_exit_fill` resuelve el cierre dentro del estado del `PaperBroker` y **no lo
escribe de vuelta en la fila de `Trade`**: el trade se queda en ACTIVE para siempre, con
`exit_price`/`pnl`/`exit_time` en `null`, aunque el OCO ya cerrara. Por eso el tab Operations
del builder conserva las dos fuentes con un selector "Broker" / "Run" en vez de sustituir una
por la otra.

Pendiente (no hecho en este cambio): que `_handle_oco_exit_fill` cierre su `Trade` como ya
hace `_handle_independent_exit_fill` vía `position_manager.handle_exit_fill`. Cuando eso
exista, el selector sobra y la tabla persistida pasa a ser la única fuente.

---

## Bitunix futuros daba por LLENADA toda orden cancelada a mano — ARREGLADO 2026-07-31

Síntoma: la estrategia `test-oss` mostraba tres cortos de LTCUSDT como posición abierta
(`Trade.status = ACTIVE`) cuando en la app de Bitunix constaban CANCELADOS y nunca se
ejecutaron. El botón "Re-sync broker" contestaba "el broker dice lo mismo que la base de
datos", que era falso.

### Causa

`BitunixBroker.get_order_status`, en el camino de futuros, no preguntaba por la orden:

```python
pendientes = self.account_data_provider.futures.pending_orders(symbol)
sigue_viva = any(str(o.get("orderId")) == str(order_id) for o in pendientes)
return OrderStatus.NEW if sigue_viva else OrderStatus.FILLED
```

`get_pending_orders` lista solo las órdenes VIVAS. Una orden cancelada a mano también
desaparece de ahí, así que la inferencia "ausente ⇒ llenada" es sencillamente falsa.

La cadena completa del daño:

1. El worker `run_live_market_feeds` pregunta, recibe FILLED.
2. `_reconcile_order` sintetiza un execution report → `handle_execution_report` →
   `position_manager.mark_entry_filled` → `Order.status = FILLED`, `Trade.status = ACTIVE`.
3. A partir de ahí la orden ya no está en `_LIVE_STATUSES`, así que **ninguna reconciliación
   posterior vuelve a mirarla**. El estado falso queda congelado.

Evidencia en BD (trades 1976/1977/1978, run 234): creados 17:20:16, 17:20:52 y 17:25:11, y
"llenados" los tres entre 17:27:05 y 17:27:27 — 22 segundos, o sea una única pasada de
polling, no tres fills independientes. `fill_price` coincide exacto con el precio límite de
cada uno (45.42 / 45.39 / 45.38), que es lo que devuelve `_expected_fill_price`, no un precio
de ejecución real. Ids de Bitunix: 2082878949264547840, 2082879103115870208,
2082880194939265024.

Descartado como causa: un error de API. `unwrap` levanta ante `code != "0"` con `data: null`,
así que un `10004 Invalid IP` habría hecho fallar la consulta, no devolver lista vacía.

### Arreglo

1. `BitunixFuturesClient.order_detail(order_id)` → `GET /api/v1/futures/trade/get_order_detail`,
   que responde por la orden concreta esté viva o cerrada. Estados: `INIT`, `NEW`,
   `PART_FILLED`, `CANCELED`, `FILLED` (ojo: `PART_FILLED`, no `PARTIALLY_FILLED` — la
   traducción está en `_FUTURES_STATUS`).
2. `get_order_status` en futuros usa ese endpoint. Una orden que el exchange dice no conocer
   devuelve **NEW, no FILLED**: la ignorancia no es un fill. Equivocarse hacia NEW cuesta otra
   consulta; equivocarse hacia FILLED coloca un TP/SL real contra una posición inexistente.
3. `position_manager.revert_phantom_entry_fill` — repara lo ya escrito: deshace el fill
   (entrada a CANCELED sin `fill_price`/`filled_at`, `Trade` a CANCELLED) y cancela cualquier
   TP/SL que se hubiera colocado apoyándose en él.
4. `order_tracker._reverify_active_entry` — el re-sync ahora re-verifica también la entrada de
   los trades ACTIVE, que es la única forma de que un estado falso ya congelado se pueda
   reparar. Cuesta una llamada por trade abierto.
5. `resync_strategy` devuelve `{"changes", "errors", "checked"}` en vez de una lista.
   "Pregunté y no había cambios" y "no pude preguntar" ya no se ven iguales en la UI.

Tests: `app/test_bitunix_order_status.py` (9, pasan).

### Pendiente: el camino de SPOT tiene la misma inferencia

`get_order_status` en spot sigue haciendo `if not data: return OrderStatus.FILLED`. Se dejó
sin tocar A PROPÓSITO: no hay un endpoint de detalle de orden de spot comprobado contra la API
real con el que sustituirla, y cambiarlo a ciegas dejaría los fills de spot sin detectar (y
por tanto sin TP/SL). Antes de tocarlo hay que confirmar qué devuelve
`query_matching_orders` para una orden NEW y para una CANCELED. Queda un `logger.warning` en
ese camino para que se vea cuando ocurre.

### Nota de operación: whitelist de IP

Las API keys de Bitunix están restringidas por IP (`code=10004 Invalid IP` desde una máquina
no autorizada). Si la IP del servidor que corre el backend no está en la whitelist, TODAS las
consultas de estado fallan; `_reconcile_order` se las traga correctamente (un error de red no
es un fill), pero entonces nada se reconcilia nunca. Con el cambio 5 de arriba eso ya se ve en
la UI en vez de reportarse como "todo al día".

---

## El backtest "ganaba" dinero con 0 operaciones cerradas — ARREGLADO 2026-08-01

Síntoma: una corrida termina con `0 trades`, `Win/Loss split: no trades yet`,
`Long/Short split: no trades yet`... y sin embargo `final_capital = 12.998,46` sobre 10.000
iniciales, `total_pnl = 2.998,46`, `total_fees = 2.998,46` (el MISMO número) y un APR del
198,82%.

### Causa 1 — el capital era la CAJA, no el patrimonio

`paper_runner` hacía `stats.update_capital(broker.get_balance()["USDT"])`. Eso no es el
capital: es el efectivo. El `PaperBroker` simula al contado, así que **vender acredita el
importe en USDT en el acto** y comprar lo debita (`app/brokers/paper.py::_fill`). Una posición
corta todavía abierta deja la caja inflada con el producto de una venta que aún no se ha
recomprado — y `get_balance()` devuelve solo `{"USDT": ...}`, sin el activo debido.

La corrida terminó con UN corto abierto de 0,045 BTC @ 66.699,07. Reproducido con esos
números exactos:

| | |
|---|---|
| caja (lo que se informaba como capital) | **12.998,46** |
| equity real (posición valorada a mercado) | **9.997,00** |
| P&L real | **−3,00** |
| comisión realmente pagada | **3,00** |

Los 2.998,46 de "beneficio" eran, al céntimo, `0,045 × 66.699,07`: el importe de la venta
pendiente de recomprar. Dinero que no existía.

**Arreglo:** `PaperBacktestRunner._equity(price)` = efectivo + valor de mercado de lo abierto
(un largo SUMA `qty × precio`, un corto lo RESTA; la caja ya lleva la pata contraria de la
entrada, así que se compensan y queda el no realizado como única diferencia). Verificado en
ambos sentidos: abrir deja el equity en `inicial − comisión`, y un movimiento de +3.000 puntos
da `+300` en largo y `−300` en corto sobre 0,1 BTC. Solo se valoran posiciones del par de la
corrida; un grafo multi-par necesitaría un precio por símbolo.

Esto arregla de paso `total_pnl`, `total_pnl_pct`, `apr`, la curva de equity y
`max_drawdown`, que salían todos del mismo número inflado.

**Actualización:** este cálculo ahora vive acá, en este repo, como
`brokers/paper.py::PaperBroker.mark_to_market_equity(symbol, price)` (mismo
cuerpo, mismo docstring) -- se extrajo de `luarix-web-server/backtesting/execution/paper_runner.py::PaperBacktestRunner._equity`,
que ya no existe (ese runner ahora llama directo a este método). Es lógica
de trading pura sobre el estado del `PaperBroker`, no tenía por qué vivir en
Django. Test de regresión con estos mismos números en
`test_paper_broker_mark_to_market_equity.py` (raíz de este repo).

### Causa 2 — `total_fees` no son comisiones

`app/rendering/stats.py`:

```python
total_fees = self._trade_pnl_sum - self.total_pnl   # residuo, no comisiones
total_fees_abs = abs(total_fees)
```

Es un **residuo de cuadre** entre la suma de P&L de operaciones cerradas y la variación de
capital. Solo coincide con las comisiones cuando no queda nada abierto. Con 0 operaciones
cerradas, `_trade_pnl_sum = 0` y el "fee" pasa a ser la variación de capital entera — de ahí
que `total_fees` y `total_pnl` fueran idénticos.

**Arreglo:** `PaperBacktestRunner._fees_paid` acumula la comisión REAL de cada fill desde el
execution report (`n` = comisión en activo base × `L` = precio de ejecución, que es el mismo
`commission_quote` que el broker descuenta del balance). `app/rendering/stats.py` no se toca
—convención del repo—; el runner usa su propio contador al persistir y al emitir por WS.

### Causa 3 — "0 trades" no decía que había algo abierto

`n_trades` cuenta solo operaciones CERRADAS, lo cual es correcto, pero el log final no
mencionaba las abiertas. El resultado era indistinguible de "no pasó nada". Ahora la línea
final dice cuántas quedaron abiertas al cerrar el período, y las comisiones pagadas.

### Además: los logs de decisión ya no se recortan

El tope de 2.000 entradas de `curate_and_append_logs` recortaba por orden de llegada, así que
se comía los `if`/`weighted-score` que explican POR QUÉ la estrategia decidió. Ahora
`ALWAYS_KEPT_NODE_TYPES` deja siempre pasar los nodos de decisión (if, weighted-score,
numeric-threshold, structure-trend, órdenes, guardas de riesgo, stop-workflow, log/assert) y
el tope se aplica solo a indicadores y detectores, que producen una línea por vela y por nodo.

Y se añadieron plantillas de narración para `if`/`if-else` y `weighted-score`, que no tenían y
caían al genérico truncado a 240 caracteres:

```
if -> CORTA: 15.0 greater_or_equal 50.0 -> False
if -> PASA: 0 less_than 1.0 -> True [and] 0 less_than 1.0 -> True
weighted-score: 35.0 puntos
```

---

## Bitunix: el kline de SPOT ignora el rango — ARREGLADO 2026-08-01

Síntoma al pedir cobertura de un backtest largo:

> `Faltan velas de LTCUSDT 4h para el rango solicitado: hay 201 de 923 esperadas, cubriendo de
> 2026-06-29 08:00 a 2026-08-01 16:00 UTC.`

### Lo que pasa de verdad

Comprobado contra la API real (el kline es público, no le afecta la whitelist de IP):

| endpoint | `limit` | `startTime` | `endTime` | resultado |
|---|---|---|---|---|
| `openapi.bitunix.com/api/spot/v1/market/kline` | ignorado | **ignorado** | **ignorado** | SIEMPRE las mismas 201 velas más recientes |
| `fapi.bitunix.com/api/v1/futures/market/kline` | respetado | ignorado | **respetado** | 200 velas que TERMINAN en `endTime`, más reciente primero |

Las 201 velas del error son, literalmente, la única respuesta que el kline de spot sabe dar.
Da igual lo que se le mande.

El código ya tenía paginación (`PAGE_SIZE=200`, `MAX_PAGES=500`) pero avanzaba **hacia
adelante** moviendo `startTime`, y `startTime` no lo respeta ningún kline de Bitunix: la
primera página devolvía la ventana reciente, el cursor saltaba a su último timestamp —
pasándose del final pedido — y el bucle terminaba con una sola página.

### Arreglo

1. **Se pagina hacia ATRÁS** contra el kline de **futuros**, anclando en `endTime`: cada vuelta
   pide "las 200 anteriores a la más antigua que ya tengo". Verificado: 6 páginas → 1.200 velas
   de 4h **sin un solo hueco**.
2. `_to_candle` acepta las dos formas, que son distintas:
   - spot: `{"ts": "2026-08-01T16:00:00Z", ..., "volume": "137.149"}` (ISO)
   - futuros: `{"time": "1785585600000", ..., "baseVol": "232675.4"}` (ms **como cadena**)
   Sin esto toda vela de futuros se descartaba en silencio (`ts_val` salía `None`).
3. `_parse_ts` reconoce milisegundos en **cadena de dígitos**. Antes solo int/float o ISO, así
   que `"1785585600000"` caía en la rama ISO y reventaba con `month must be in 1..12`.
4. Eliminado `_kline_page` (la paginación de spot hacia adelante): ya no lo llamaba nadie y su
   docstring afirmaba que `startTime` funcionaba.

Resultado, con el provider real del repo:

```
LTCUSDT 4h: 1080 velas  2026-02-02 .. 2026-07-31  huecos=0
LTCUSDT 1d:  360 velas  2025-08-06 .. 2026-07-31  huecos=0
BTCUSDT 4h: 1080 velas  2026-02-02 .. 2026-07-31  huecos=0
```

### ⚠ Son precios de FUTUROS perpetuos

Es la única fuente de Bitunix con histórico paginable. Para el mismo par se mueven casi igual
que el spot, pero no son idénticos (base, funding). Para una estrategia que opera futuros en
Bitunix —el caso de este usuario— es además la fuente correcta. Si algún día su spot admite
rangos, el sitio donde volver está marcado en `FUTURES_KLINE_URL`.

### Aparte: la cuenta de datos del backtest está fijada a PAPER

`hooks/useBacktestRun.ts` manda siempre `data_source_account: ensurePaperBrokerAccount().id`.
No hay selector en el formulario. Con PAPER, `compile_strategy` no puede descargar nada
("no hay un broker real conectado que pueda completarlas") y solo sirve lo ya cacheado. Hoy la
única vía para que descargue es poner un sub-nodo Broker real en el grafo (On Candle y/o
Get Candles). Un selector de fuente de datos en el formulario de lanzamiento sería lo natural
— pendiente, no hecho.

---

## "Faltan velas: hay N de N+1 esperadas" — el tope pedía el futuro (2026-08-01)

Síntoma: un backtest de BTCUSDT 4h con fuente Bitunix se queda largo rato en "Verificando
velas BTCUSDT 4h (bitunix)" y acaba con:

> `hay 1291 de 1292 esperadas, cubriendo de 2025-12-29 12:00 a 2026-08-01 12:00 UTC`

**Una sola vela**, la del final. No es la paginación de futuros: esa funcionó — dejó
`bitunix_btcusdt` 4h con 19.613 velas hasta 2026-08-01, por delante de las 19.583 de
`binance_btcusdt` (que se quedaba en 2026-07-27). Comprobado después: cero huecos en todo el
rango.

### Causa

`last_closed_period_end(tf, now)` devuelve el INSTANTE en que cerró el último período. Para
velas de 4h a las 14:44, eso son las 12:00 — que es, exactamente, el `open_time` de la vela
**que se está formando ahora mismo** (12:00-16:00).

`compile_strategy` usa ese valor como tope INCLUSIVO de un rango que se compara contra
`open_time`, así que exigía esa vela. Nadie la tiene: no ha cerrado.

```
ahora                     2026-08-01 14:44
last_closed_period_end    2026-08-01 12:00   <- open de la vela EN CURSO
last_closed_candle_open   2026-08-01 08:00   <- última CERRADA (cerró a las 12:00)
```

Con el tope viejo se esperaba una vela más de las que puede haber; de ahí el "N de N+1"
sistemático. Y no era determinista en apariencia: si el exchange ya había publicado la vela en
curso (Bitunix lo hace, con valores parciales), la cuenta cuadraba y el backtest arrancaba...
sobre una vela incompleta.

### Arreglo

`marketdata/coverage.py::last_closed_candle_open(timeframe, now)` — un período entero antes,
con retroceso por calendario para "1M". `PaperBacktestRunner` lo usa para `run_end`.

Resuelve las dos cosas a la vez: deja de pedir una vela inexistente, y deja de incluir la vela
en curso (parcial) en el backtest.

`last_closed_period_end` NO cambia — su semántica como "instante de cierre" es correcta y sus
tests siguen valiendo. Solo tenía un llamador en producción, que era el que la usaba para algo
que no era.

Tests: `marketdata/tests/test_coverage.py::LastClosedCandleOpenTests` (6), incluidos el borde
exacto y el cruce de año en mensual. Sin correr en esta máquina.

---

## El backtest se acota a los datos que existen, no al reloj (2026-08-01)

Después de arreglar `last_closed_candle_open` (§ anterior), el 4h pasó pero el 1d seguía
fallando con `hay 231 de 232 esperadas`. Comprobado contra la BD: **cero huecos** en el rango, y
la vela "que faltaba" sí estaba... al mirarla después. Era una carrera: en el instante del
chequeo, el proveedor todavía no había publicado la última vela.

Ese patrón se repite por motivos que NO son un error:

- el exchange acaba de cerrar la vela y tarda en publicarla;
- su histórico llega hasta cierta fecha (todos los pares salvo BTCUSDT se cortan antes);
- la descarga trajo hasta donde pudo.

Y el usuario no puede cambiar la fecha tope: se calcula sola desde el reloj.

### Criterio nuevo

**Un hueco EN MEDIO invalida la corrida; que la serie TERMINE antes, no.** Lo primero deja a
los indicadores calculando sobre agujeros; lo segundo solo significa que el backtest acaba
antes.

- `marketdata/coverage.py::last_cached_candle_open(provider, symbol, timeframe, upto)` — la
  vela más reciente que ya está en la base.
- `compile_strategy`: si el rango no llega hasta `end` pero SÍ está completo hasta la última
  vela real, se acepta y se anota el recorte. `CompileResult.effective_end` es el más
  restrictivo de todos los needs (si uno llega a julio y otro a mayo, la corrida termina en
  mayo — pasada esa fecha el segundo no tendría datos).
- `PaperBacktestRunner` termina su bucle en `effective_end` y lo DICE en el log
  ("Datos disponibles hasta X, el reloj daba Y").

El recorte se intenta **antes** de exigir un broker que descargue, así que "Only cached candles
(no download)" ahora corre sobre el rango que haya en vez de rechazarse de plano. Era
literalmente lo que pedía el usuario.

### Verificado contra la BD real

```
tope del reloj  2026-08-01: hay 232 de 233 -> FALLA (así fallaba)
recortado a la última real 2026-07-31: hay 232 de 232 -> PASA

hueco EN MEDIO (rango que empieza antes del histórico):
   hay 19.613 de 20.998 -> sigue FALLANDO, correcto
```

El recorte no tapa agujeros reales: solo deja de exigir el futuro.

---

## `PaperBroker.place_order` reventaba CUALQUIER orden MARKET al primer `on_candle` (2026-08-07)

Descubierto verificando, con un `PaperBroker` real (no un doble de test), el trabajo de OCO/
stop-loss/take-profit de `luarix-orchestator` (`workflow/backtesting/position_tracking.py`) --
pero el bug es previo a esa sesión y afecta a CUALQUIER orden de mercado, no solo a las nuevas.

`place_order()` (linea ~507) calculaba `price = Decimal(str(order.price)) if order.price else
None`. Para una orden MARKET, `order.price` es `None` (nunca se pasa un precio) -- y el
comentario ya existente en el propio método decía explícitamente que MARKET "también terminaba
como LIMIT interno" (comportamiento pre-existente). El problema: `_filled()` (el matching de
`on_candle()`) hace `float(order.price)` SIN resguardo para esa rama --

```python
if order.side == OrderSide.BUY:
    return candle.low <= float(order.price)   # float(None) -> TypeError
return candle.high >= float(order.price)
```

Reproducido con un `PaperBroker` real: `place_order` con una orden MARKET, seguido de un
`on_candle()` -- revienta con `TypeError: float() argument must be a string or a real number,
not 'NoneType'` en la primerísima vela que intenta emparejarla. Nunca se había ejercitado esta
ruta con un broker real de punta a punta (los tests anteriores de `PlaceMarketOrderAction`
usaban gateways falsos que no pasan por `_filled()`).

**Fix** (`brokers/paper.py::place_order`, rama `else` que arma `order_type = OrderType.LIMIT`):
si `price` sigue siendo `None` ahí, se rellena con `self._last_close` -- el cierre de la vela
que `on_candle()` está procesando AHORA MISMO (se setea al principio de `on_candle`, antes de la
cola de matching), que es exactamente lo que "ejecutar a mercado" significa. No toca la rama
`STOP_LOSS_LIMIT`: esa usa `order.stop_price` para matching y fill (`_filled`/`_fill`), nunca
`order.price`, así que dejarlo en `None` ahí sigue siendo inofensivo.

Verificado con un `PaperBroker` real (shim `app.*`, ver la nota de estado en
`luarix-orchestator/workflow/adapters/trading_framework_market_data_adapter.py`): orden MARKET
BUY seguida de `on_candle()` ya no revienta y llena al `close` de esa vela.

## El paquete no importaba en absoluto: `app/` era bytecode huérfano -- ARREGLADO 2026-08-10

Encontrado al empezar la limpieza de la rama `ossuan_cleaning`. Los 53
imports internos de `brokers/` y `core/` seguían apuntando a `app.*`
(`from app.brokers.base import Broker`), pero `app/` **ya no contenía
ningún `.py`**: 47 archivos, todos `.pyc` dentro de `__pycache__`, sobras
de un checkout anterior al aplanado del árbol. Lo mismo pasaba con
`backtesting/`, `pandas_luarix/` y `luarix_rest_api/` -- cero fuentes,
solo bytecode.

Por eso `git status` daba limpio y el problema era invisible:
`__pycache__` está en `.gitignore`, y una carpeta que solo contiene
archivos ignorados no aparece como untracked. Ninguna de esas 4 carpetas
estaba en `git ls-tree HEAD`.

**Consecuencia**: `import brokers.paper` reventaba con
`ModuleNotFoundError: No module named 'app.brokers.base'`. El paquete
estaba roto en HEAD y nadie lo notaba porque el único consumidor
(`luarix-orchestator`) protege esos imports con
`pytest.importorskip("brokers.paper")` -- sus tests contra el `PaperBroker`
real se estaban SALTEANDO en silencio, no pasando.

**Arreglo**: borradas las 4 carpetas fantasma; los 53 `from app.` →
`from luarix_trading.`; verificado importando los 28 módulos del paquete
uno por uno (cero rotos) y los 39 tests en verde.

## Por qué el paquete es `luarix_trading.*` y no `brokers`/`core` planos (2026-08-10)

Instalar `brokers` y `core` como paquetes top-level en `site-packages` es
pedir una colisión de nombres: cualquier otra librería que se llame igual
gana o pierde según el orden de `sys.path`. Es exactamente el bug que ya
mordió a `luarix-orchestator`, donde una carpeta `grpc/` en la raíz del
repo tapaba a la librería `grpcio` instalada (ver `docs/plans/bugs.md` de
ese repo). Decidido con el usuario: un único paquete raíz
`luarix_trading/`, con `brokers/` y `core/` como subpaquetes.

**Los consumidores tienen que actualizar sus imports** --
`luarix-orchestator` usa 6 (`brokers.paper`, `core.models.orders`,
`core.models.signals`, y `app.rendering.stats`).

## `Trend` se define en `core/models/market.py`, ya no se importa (2026-08-10)

`core/models/market.py` importaba `Trend` de `tradingview/types.py`, el
port del indicador SMC de LuxAlgo. Era la ÚNICA dependencia de `brokers/`+
`core/` hacia cualquier otra carpeta del repo: arrastraba 362 líneas de
estructuras SMC por un enum de dos valores. Como `tradingview/` es lógica
de indicadores (territorio de `pandas-luarix`, no de un paquete de
brokers), se eliminó del repo y `Trend` se define local, con los mismos
valores (-1/1) para no romper nada ya serializado.

## `rendering/stats.py` → `core/stats.py` (2026-08-10)

462 líneas de stdlib puro (`TradeRecord`, `BacktestStats`) que no
renderizan nada: son estadísticas de trades cerrados. Estaban bajo
`rendering/` por accidente histórico. Se movieron a `core/stats.py` y el
resto de `rendering/` se borró. `luarix-orchestator` las importa en
`workflow/backtesting/backtest_runner.py` -- ese import hay que
actualizarlo (`app.rendering.stats` → `luarix_trading.core.stats`).

---

# Auditoría del contrato de broker: qué faltaba para operar de verdad (2026-08-11)

Revisión pedida por el usuario: *"este proyecto debe ser capaz de operar con un broker, sea
Binance o Bitunix, sea spot o futuros"*. Lo que sigue es lo que faltaba, lo que estaba roto y
lo que se ha hecho. Las seis operaciones que pidió (última vela / listado de velas, saldo
filtrable, posiciones activas, órdenes abiertas, crear y editar órdenes, detalle de una
`order_id`) están las seis en `brokers/base.py::Broker` y funcionan con los dos brokers en los
dos mercados.

## Resumen: qué había, qué hay

| Operación | Antes | Ahora |
|---|---|---|
| Última vela / N velas | **no existía en `Broker`**; había que alcanzar a mano `broker.market_data_provider`, que devolvía DataFrame en Binance y `list[Candle]` en Bitunix | `get_last_candle()` / `get_candles()`, `list[Candle]` siempre, con `market=` |
| Velas de un rango | solo en el provider, sin `market` | `get_historical_candles()` |
| Saldo | `get_balance(market)`, sin filtro por activo | `get_balance(market, asset)` |
| Posiciones activas | Binance devolvía **saldos de spot**; Bitunix devolvía **`{}` fijo** | `get_positions(market, symbol)` -> `list[BrokerPosition]` |
| Órdenes abiertas | `list[dict]` crudo, distinto en cada broker | `list[OrderInfo]` normalizado, con `.raw` |
| Detalle de `order_id` | **no existía** | `get_order(symbol, order_id, market)` -> `OrderInfo` |
| Crear orden | ok | ok |
| Editar orden | Binance **reventaba con `NameError`**; Bitunix no modificaba nada | `update_order(..., price=, quantity=, stop_price=, tp_price=, sl_price=)` |
| Apalancamiento | no existía | `set_leverage(symbol, leverage)` |
| Último precio | solo spot | `get_ticker(symbol, market)` |

## Bugs encontrados y corregidos

### 1. GRAVE — `BinanceBroker.update_order` cancelaba y luego reventaba

Su cuerpo referenciaba `new_quantity`, `new_price`, `new_stop_price` y `new_stop_limit_price`:
**cuatro variables que no existían en ningún sitio** (la firma era `(symbol, order_id)` a
secas). Remataba con `OrderStatus.from_binance(...)`, un método que tampoco existe.

La secuencia real habría sido: `cancel_order()` -> `NameError`. O sea, **la orden cancelada y
sin sustituta**: una posición desprotegida y un traceback que no menciona en ningún sitio que
el stop ya no está. Nadie lo notó porque nada lo llamaba.

Ahora: futuros usa `futures_modify_order` (enmienda nativa, conserva el id); spot cancela y
recoloca respetando tipo, `timeInForce` y `stopPrice` originales, y devuelve el **id nuevo**.

### 2. GRAVE — `BitunixBroker.get_positions()` devolvía `{}` fijo

Literalmente `return {}`. Este broker afirmaba no tener ninguna posición abierta pasara lo que
pasara. Y la constante del endpoint (`PENDING_POSITIONS = "/api/v1/futures/position/get_pending_positions"`)
llevaba declarada desde hacía tiempo en `bitunix_futures.py` **sin que nadie la llamara**.

Ahora: `BitunixFuturesClient.pending_positions(symbol)` y normalización a `BrokerPosition`.

### 3. GRAVE — `BinanceBroker.get_positions()` devolvía saldos de SPOT

`{asset: amount for asset, amount in self.get_balance().items() if amount > 0}` — sin mirar
`market` ni llamar a `futures_position_information` en ningún momento. Consecuencias: una
cuenta de futuros con cortos abiertos aparecía **vacía**, y una con USDT parado aparecía "en
posición". Misma familia que el bug ya documentado de `place_order` colocando en spot.

### 4. GRAVE — `BitunixBroker` no tenía el candado de trading real

`_validate_pre_trade` (el doble candado `trading_mode == "live"` + `allow_live_trading`) existía
**solo en Binance**. Bitunix — el único de los dos con el que el usuario opera de verdad, y sin
testnet donde equivocarse gratis — colocaba siempre. Añadido.

### 5. Bitunix devolvía las velas al revés, y `limit` cogía las MÁS ANTIGUAS

`get_last_candles` hacía `klines[:limit]` sobre una respuesta que llega **de la más reciente a
la más antigua**. O sea que se quedaba con las `limit` más VIEJAS del bloque y las devolvía en
orden descendente. Con `limit=1`, "la última vela" era la vela más antigua disponible.

Ahora se ordena ascendente y se recorta por el final. Cubierto por
`tests/test_broker_contract.py::VelasTests::test_la_ultima_vela_es_la_mas_reciente`.

### 6. `limit=N` devolvía N-1 velas en Binance, y Bitunix spot colaba la vela EN CURSO

Comprobado contra la API real (2026-08-11 15:57 UTC, BTCUSDT 1h): Binance devolvía 4 velas
pidiendo 5 (porque la última era la vela en formación y se descartaba), y el kline de spot de
Bitunix devolvía la de las 15:00 — sin cerrar, con OHLC parcial, marcada `is_closed=True`.

Una vela parcial marcada como cerrada es de las peores cosas que puede tragarse un indicador:
su OHLC **cambia entre dos consultas del mismo instante**. Ya hay un incidente de esta familia
más arriba en este fichero (`last_closed_candle_open`).

Ahora se pide una de más y se descarta la no cerrada. Binance compara `close_time` contra el
reloj; Bitunix **deduce** la duración del intervalo del espaciado entre velas — no de una tabla,
porque sus dos klines usan códigos distintos para el mismo intervalo (`"240"` vs `"4h"`) y una
tabla duplicada se desincroniza.

Verificado en vivo, los cuatro caminos coinciden ahora:

```
ahora UTC: 2026-08-11 15:57
binance spot     -> 5 velas, ultima 14:00 close=63770.03
binance futures  -> 5 velas, ultima 14:00 close=63747.0
bitunix spot     -> 5 velas, ultima 14:00 close=63770.02
bitunix futures  -> 5 velas, ultima 14:00 close=63747.0
```

(Que spot y futuros difieran ~23 puntos es lo correcto: son mercados distintos. Que los dos
brokers coincidan **dentro** de cada mercado es la señal de que el selector llega al endpoint.)

### 7. El `market` no llegaba a los datos de mercado

`BinanceMarketDataProvider` llamaba siempre a `get_klines`/`get_symbol_ticker` (spot). Un grafo
configurado en futuros calculaba sus indicadores sobre precios de **contado** sin que nada lo
dijera. Es el mismo bug que ya está documentado más arriba para `place_order`, pero en el lado
de los datos — se arregló aquél y no éste. Ahora hay `futures_klines`, `futures_symbol_ticker`
y `futures_order_book`.

### 8. `place_oco_order` devolvía 2 elementos en el camino de error

La firma dice `tuple[str, OrderAck, OrderAck]` y el camino de éxito devuelve tres, pero el
`except` devolvía `return rejected, rejected`. Un rechazo de Binance reventaba en el
desempaquetado del llamador (`oco_id, tp, sl = ...`) con un `ValueError` que no menciona a
Binance por ningún lado — justo cuando lo que hacía falta era leer el motivo del rechazo.

### 9. `BrokerFactory` devolvía `None` en silencio

`AvailableBrokers` incluía `KUCOIN` y `MT5` sin implementación detrás (`case ...: pass`), y el
`case _: pass` final tragaba cualquier nombre desconocido. `get_broker("KUCOIN")` devolvía
`None` y quien lo recibiera reventaba mucho después con un `AttributeError` que no mencionaba
KuCoin. Ahora levanta `ValueError` nombrando los disponibles.

`MT5` se ha quitado del enum porque además **no cabe en esa firma**: `MT5Broker` no se conecta
con api_key/secret sino con login/password/servidor de un terminal instalado. Se construye
directamente.

### 10. La factory pedía credenciales de TESTNET a Bitunix, que no tiene testnet

`__create_bitunix__` hacía `credentials.resolve(bool(testnet))` con `testnet=True` **por
defecto**. Bitunix no tiene testnet, así que devolvía `("", "")` y la primera llamada fallaba
con un `10003 API key inexistente` que no dice nada de la causa real. Y ocurría con el default,
o sea siempre que alguien no lo pensara.

Ahora la factory llama a `resolve(False)` para Bitunix, y `BrokerCredentials.resolve()` cae a
las claves de producción cuando no hay de testnet.

### 11. `MarketDataProvider.async_get_candles` era `@abstractmethod` y nadie lo cumplía

Las tres implementaciones (Binance, Bitunix, Yahoo) lo tenían como `pass`: devolvían `None` en
silencio. Ahora es concreto y levanta `NotImplementedError`.

### 12. Bitunix `list_active()` devolvía `[]`

Se lee como "este broker no opera nada". El paquete de PyPI tiene `get_trading_pairs()`,
simplemente no se llamaba.

## Lo que se ha CERRADO del pendiente anterior

**"El camino de SPOT tiene la misma inferencia"** (§ *Bitunix futuros daba por LLENADA toda
orden cancelada a mano*): `get_order_status` en spot hacía `if not data: return FILLED`, o sea
que una orden cancelada a mano se marcaba como llenada — el mismo bug que se arregló en futuros.

Se dejó sin tocar entonces porque no había endpoint de detalle de spot con el que sustituirla.
La solución ahora **no necesita uno**: se combinan las dos fuentes que sí existen.

- `query_matching_orders` devuelve las **ejecuciones** de la orden. Si trae algo, la orden llenó.
- Si no trae nada, se mira la lista de **pendientes**. Si aparece ahí, sigue viva.
- Si no aparece en **ninguno de los dos sitios**, se levanta `BitunixApiError`. No se inventa un
  estado: "no la encuentro" no es "llenó".

Vive en `account_data/bitunix.py::get_order`. Cubierto por
`test_broker_contract.py::OrdenesTests::test_spot_de_bitunix_levanta_si_no_conoce_la_orden`.

## Cambios que ROMPEN a los consumidores

`luarix-orchestator` y `luarix-web-server` consumen este paquete. Estos cambios de firma hay que
propagarlos:

| Qué | Antes | Ahora |
|---|---|---|
| `Broker.get_positions()` | `dict` (`{símbolo: cantidad}` o `{activo: saldo}` según broker) | `list[BrokerPosition]`, con `market=` y `symbol=` |
| `Broker.get_open_orders()` | `list[dict]` crudo del exchange | `list[OrderInfo]` (el crudo sigue en `.raw`) |
| `Broker.update_order()` | `(symbol, order_id)` | `(symbol, order_id, *, price, quantity, stop_price, tp_price, sl_price, market)` |
| `Broker.get_balance()` | `(market)` | `(market, asset=None)` |
| `Broker.get_ticker()` | `(symbol)` | `(symbol, market="spot")` |
| `AvailableBrokers` | tenía `KUCOIN` y `MT5` | solo `PAPER`, `BINANCE`, `BITUNIX` |
| `BrokerFactory.get_broker()` | devolvía `None` si no lo conocía | levanta `ValueError` |

Los añadidos con default (`asset`, `market`, `symbol`) no rompen llamadas posicionales
existentes; los que cambian el **tipo de retorno** (`get_positions`, `get_open_orders`) sí.

`MarketDataProvider`: `get_last_candles` y `get_historical_candles` ganan `market=` y
`get_last_candles` gana `format=`. Cualquier provider de fuera de este repo que herede de la
clase abstracta tiene que actualizar sus firmas.

## Lo que sigue SIN verificar contra la API real

Se declara aquí para que nadie lo dé por probado:

- **Todo el camino de Binance futuros.** La cuenta disponible tiene restricción geográfica sobre
  esos endpoints (ya estaba anotado más arriba para `place_order`; aplica igual a
  `futures_position_information`, `futures_modify_order` y `futures_change_leverage`). La forma
  de las llamadas sale de la documentación y de la firma de `python-binance`.
- **Bitunix `modify_order`, `pending_positions` y `change_leverage`.** Los tres endpoints están
  documentados por Bitunix pero no se han ejercitado contra la cuenta real — hacen falta las API
  keys, que el usuario todavía no ha puesto en el `.env`.
- **Los nombres de campo de `pending_positions`.** `qty`, `side`, `avgOpenPrice`, `markPrice`,
  `unrealizedPNL`, `positionId`, `marginMode` salen de la documentación. Si alguno no coincide,
  `BrokerPosition.from_bitunix_futures` devolverá ceros en vez de reventar — mirar `.raw` es lo
  primero que hay que hacer si una posición sale con `entry_price=0.0`.
- **El libro de órdenes de futuros de Bitunix** levanta `NotImplementedError` a propósito: su
  endpoint no se ha verificado y devolver el de spot sería mentir.

Lo que **sí** está verificado contra la API real en esta sesión: los cuatro caminos de velas y
precio (públicos, sin credenciales), incluida la paginación del histórico de Bitunix
(59 velas de 4h en 10 días, sin huecos).

## `.env` limpiado

El `.env` del repo llevaba credenciales de **otros** proyectos: `TELEGRAM_API_TOKEN`,
`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`, y los cinco pares
`LUARIX_BACKEND_SERVER_*` / `LUARIX_BACKTESTING_SERVER_*` de Supabase. Ninguna de esas variables
la lee este paquete: son del backend Django (`luarix_rest_api`). El `.env.example`, además,
documentaba **solo** las de Django (`DJANGO_SECRET_KEY`, `FIELD_ENCRYPTION_KEY`,
`CORS_ALLOWED_ORIGINS`...) y ni una de las de este repo.

Ahora los dos ficheros contienen solo lo que este paquete lee:
`TRADING_MODE`, `ALLOW_LIVE_TRADING`, `BINANCE_API_KEY`/`_SECRET`,
`BINANCE_TEST_API_KEY`/`_SECRET`, `BITUNIX_API_KEY`/`_SECRET`.

`TEST_BINANCE_API_KEY` y `TEST_BINANCE_API_SECRET` (el nombre viejo) se siguen aceptando como
alias en `BrokerCredentials._ENV_VARS`, para que un `.env` antiguo no deje a nadie mirando un
"credenciales vacías" sin explicación.

## Notas de operación que conviene no re-descubrir

- **Bitunix restringe las API keys por IP.** Si la IP no está en la whitelist, TODA llamada
  firmada falla con `10004 Invalid IP`; los klines siguen funcionando porque son públicos. Esa
  asimetría es útil para diagnosticar: si el precio va y el saldo no, es la key o la IP. La IP
  correcta es la de `curl https://fapi.bitunix.com/cdn-cgi/trace` (campo `ip=`), que **no** tiene
  por qué coincidir con la de un "what is my IP" genérico.
- **Bitunix no tiene testnet.** Lo que se coloque con esas claves es dinero real.
- **`test_order=True` en Binance no coloca nada.** Valida contra la API y devuelve `NEW` sin
  fills. Es el default de la factory: quien espere ver una orden en el exchange y no la vea,
  que mire esto primero.
- **Editar en spot cambia el `order_id`.** No hay enmienda nativa en ninguno de los dos
  exchanges para spot: es cancelar y recolocar. Y no es atómico — entre las dos llamadas la
  protección no existe.

## Cuadernos de prueba

`notebooks/`, uno por bloque de operaciones. Escritos para ejecutarse contra la cuenta real del
usuario en cuanto ponga las claves:

- `00_setup_y_credenciales.ipynb` — factory, `.env`, y una llamada pública + una firmada para
  distinguir "no hay conexión" de "las credenciales o la IP están mal".
- `01_velas.ipynb` — última vela, listado, rango de fechas, spot vs futuros lado a lado,
  comprobación de huecos. Todo público: funciona sin claves.
- `02_saldo_y_posiciones.ipynb` — saldo total y filtrado, las dos bolsas, posiciones,
  apalancamiento.
- `03_ordenes.ipynb` — abiertas, crear, detalle por id, editar, cancelar, y un ciclo completo.
  **Las celdas que colocan están comentadas**: hay que descomentarlas a conciencia.

Se generan desde un script (`.ipynb` es JSON con el código troceado en listas de líneas y
editarlo a mano rompe el fichero); si hay que tocarlos mucho, es más cómodo regenerarlos.

---

# Documentación MkDocs y hallazgos al escribirla (2026-08-11)

Se documentó el paquete entero con MkDocs (`mkdocs.yml` + `docs/`, 21 páginas)
porque lo van a consumir `luarix-web-server` y `luarix-orchestator` y necesitan
saber usar la factory, colocar órdenes, poner TP/SL, leer balance, etc.

`docs/plans/` (este fichero incluido) queda **fuera del sitio** vía
`exclude_docs`: son notas internas de trabajo, no documentación de la librería.
Siguen en el repo.

Construye limpio en modo estricto (`mkdocs build --strict`), o sea sin enlaces
internos rotos.

## Hallazgo 1 — `MT5Broker` no declaraba ningún flag de capacidad — ARREGLADO

Al montar la tabla de capacidades para la documentación salió que `MT5Broker`
no declara `supports_oco`, `supports_futures` ni `supports_independent_orders`:
heredaba los tres en `False` de `Broker`.

Pero su `place_oco_order` **sí funciona**: pone el stop-loss y el take-profit
sobre la POSICIÓN y es el servidor de MT5 quien los gestiona. Una sola llamada
con exclusividad garantizada, que es exactamente lo que el flag promete aunque
MT5 no lo llame "OCO".

**Consecuencia**: con `supports_oco = False` Y `supports_independent_orders =
False`, un motor que consulte los dos flags para decidir cómo proteger una
posición se queda **sin ningún camino válido** contra este broker. No es un bug
que haya mordido todavía (nadie opera MT5 hoy), pero estaba armado.

Arreglado declarando los tres explícitamente, con el motivo de cada uno:

| | Valor | Por qué |
|---|---|---|
| `supports_oco` | `True` | `place_oco_order` funciona vía SL/TP de la posición |
| `supports_futures` | `False` | MT5 no separa spot de derivados; ignora `market` |
| `supports_independent_orders` | `False` | `update_order` ni siquiera modifica |

Tabla completa tras el cambio:

```
broker            futures    oco  independent
BinanceBroker        True   True         True
BitunixBroker        True  False         True
PaperBroker         False   True         True
MT5Broker           False   True        False
```

## Hallazgo 2 — `luarix-web-server` tiene los imports ROTOS (no es este repo)

Revisando cómo consumen el paquete los dos repos, para que la sección de
integración no fuera inventada, apareció que **`luarix-web-server` no puede
importar este paquete hoy**. Un find-and-replace mal hecho dejó
`marketdata/services.py` así:

```python
from luarix_trading_framework.brokers.base import Broker      # el módulo no existe
ranges.luarix_trading_frameworkend((range_start, previous))   # era `ranges.append(...)`
# ... if 2+ real providers hluarix_trading_frameworken to have ...   era `happen`
```

O sea que el reemplazo pisó la subcadena `app` **dentro de otras palabras**:
`append` → `luarix_trading_frameworkend`, `happen` → `hluarix_trading_frameworken`.
Hay al menos 4 sitios así en ese fichero.

La confusión de fondo: `luarix_trading_framework` es el nombre de
**distribución** (el de `pip install`), no el de importación. El de importación
es `luarix_trading`.

Además, otros módulos de ese repo siguen apuntando al namespace muerto `app.*`:

| Fichero | Import actual | Debe ser |
|---|---|---|
| `marketdata/services.py` | `luarix_trading_framework.brokers.*` | `luarix_trading.brokers.*` |
| `backtesting/execution/paper_runner.py` | `app.brokers.paper` | `luarix_trading.brokers.paper` |
| `marketdata/coverage.py` | `app.brokers.market_data.provider` | `luarix_trading.brokers.market_data.provider` |
| `marketdata/tests/test_bitunix_historical_candles.py` | `app.brokers.market_data.bitunix` | `luarix_trading.brokers.market_data.bitunix` |
| `backtesting/tests/test_paper_runner_independent_orders.py` | `app.brokers.paper` | `luarix_trading.brokers.paper` |

**No se ha tocado nada de ese repo** -- queda anotado acá y en
`docs/integracion/web-server.md` con la lista de ficheros.

## Hallazgo 3 — los adaptadores de `luarix-orchestator` rompen con el contrato nuevo

Verificado leyendo `workflow/adapters/trading_framework_broker_adapter.py`. Tres
puntos concretos, ya listados en la sección de cambios que rompen consumidores
pero ahora con el call site exacto:

1. `get_positions()` -> `return dict(self.broker.get_positions())` revienta con
   `TypeError`: ahora es `list[BrokerPosition]`.
2. `get_open_orders()` -> `_external_order_info(raw_order)` espera un `dict`;
   ahora llegan `OrderInfo`. **Ese método sobra entero**: era un best-effort
   sobre alias de clave (`order_id`/`orderId`/`id`, `origQty`/`qty`) cuyo propio
   docstring lo declaraba "sin verificar todavía contra un broker real". Es
   exactamente lo que hace `OrderInfo`, que sí está verificado y con tests.
3. **Ninguna** llamada de los adaptadores pasa `market`, así que un grafo
   configurado en futuros consulta posiciones, balance y velas de SPOT. Es el
   mismo bug que ya se arregló en la colocación de órdenes (`OrderRequest.market`)
   pero vivo todavía en las consultas. Los puertos (`BrokerGateway`,
   `MarketDataGateway`) no tienen el concepto de mercado -- hay que añadírselo o
   fijarlo en el constructor del adaptador.

También se anotó que `TradingFrameworkMarketDataAdapter` ya no necesita su
`isinstance(candles, DataFrame)`: existía porque el tipo de retorno variaba
según el broker, y ahora se puede pedir `format=DataFormat.OHLCV` explícito.

## `PaperBroker.get_positions()`/`mark_to_market_equity()` -- `state.positions` nunca se poblaba -- ARREGLADO 2026-08-13

Retomando el "Hallazgo 3" de arriba (punto 1: `get_positions()` rompía a
`luarix-orchestator`) durante una auditoría de qué le faltaba a la
migración de ejecución de `luarix-web-server` a ese repo. Verificado con
`grep` exhaustivo: `PaperPosition` (línea 140) se declara pero **nunca se
instancia** en código de producción de este repo -- el único
`PaperPosition(...)`/`state.positions.append(...)` de todo el repo vivía en
`tests/test_paper_broker_mark_to_market_equity.py`, construido a mano. Los
fills reales viven en `state.filled_orders`/`state.oco_orders` (poblados de
verdad en `_fill()`), un campo que `state.positions` nunca sincronizaba.

**Consecuencia real**: `get_positions()` siempre devolvía `[]`, y
`mark_to_market_equity()` siempre devolvía solo la caja (nunca el valor de
mercado de una posición abierta) -- en CUALQUIER corrida real, no solo en
el caso hipotético. `luarix-web-server` nunca lo notó porque
`workflows/execution/operations_snapshot.py::_pair_entries_with_ocos`
evita `get_positions()` a propósito, reconstruyendo desde
`filled_orders`/`oco_orders` directo -- ese código SÍ funciona. El bug solo
mordía a `luarix-orchestator` (`workflow.backtesting.BacktestRunner` llama
`mark_to_market_equity` en cada vela) y a cualquier nodo `open-positions`.

**Arreglo**: portado el mismo criterio de `_pair_entries_with_ocos` (que
YA estaba probado en producción) a un método nuevo,
`PaperBroker._open_position_entries()` -- empareja cada entrada FILLED
(no pierna de OCO) con la próxima OCO creada para el mismo símbolo, en
orden cronológico; una entrada sin OCO asociada (sin stop-loss/take-profit)
queda abierta indefinidamente. `get_positions()`/`mark_to_market_equity()`
ahora leen de ahí, no de `state.positions` (que sigue existiendo, sin
tocar, por si algún consumidor externo la usa -- pero confirmado que
ninguno lo hace hoy).

`tests/test_paper_broker_mark_to_market_equity.py` reescrito para armar el
estado vía `filled_orders`/`oco_orders` (antes armaba `PaperPosition` a
mano, probando un mecanismo que el código real nunca ejercitaba) -- mismos
5 casos de negocio que antes (corto no infla equity, largo suma su valor,
cerradas se ignoran, otros símbolos se ignoran) + `GetPositionsTests` (5
casos nuevos, incluido el emparejamiento cronológico con 2 entradas
secuenciales del mismo símbolo). Suite completa: **94 passed, 1 failed**
(el 1 que falla, `test_binance_si_respeta_testnet`, es una llamada de red
real a la API de Binance, preexistente, no relacionada).

## `TradingFrameworkBrokerAdapter` en `luarix-orchestator`: los 2 bugs restantes del "Hallazgo 3" -- 1 arreglado, 1 documentado (2026-08-13)

Misma sesión que la entrada de arriba, verificando el resto de lo que
"Hallazgo 3" ya había anotado:

- **Punto 1 (`get_positions()` revienta con `dict(...)`)**: arreglado en
  `luarix-orchestator` en la misma pasada -- ver
  `luarix-orchestator/docs/plans/bugs.md`.
- **Punto 2 (`get_open_orders()`/`_external_order_info` espera un `dict`,
  llega `OrderInfo`)**: **arreglado** -- `_external_order_info` ahora lee
  los atributos tipados de `OrderInfo` directo (`.order_id`, `.symbol`,
  `.side.value`, `.quantity`, `.price`), sin adivinar alias de clave. Test
  nuevo con un broker doble (no `PaperBroker`) que devuelve `OrderInfo`
  real, confirmando que la traducción no revienta. Ver
  `luarix-orchestator/docs/plans/bugs.md` para el detalle.
- **Punto 3 (ningún adaptador pasa `market`, así que un grafo de futuros
  consulta spot)**: **NO arreglado, documentado a propósito**. Los puertos
  de `luarix-orchestator` (`BrokerGateway`) no tienen el concepto de
  mercado todavía -- añadirlo bien (¿parámetro del constructor del
  adaptador? ¿de cada nodo?) es una decisión de diseño que se solapa
  directamente con portar trading en vivo (la primera vez que un grafo real
  necesita operar futuros de verdad) -- no vale la pena decidirlo aislado
  hoy. Queda anotado en `docs/plans/execution_migration_roadmap.md` de ese
  repo como parte de esa iniciativa.

Checklists de migración completos en `docs/integracion/orchestator.md` y
`docs/integracion/web-server.md`.

---

# Extracción de los brokers a luarix-exchange-library (2026-10-14)

Plan y detalle en `docs/plans/exchange_library_extraction.md` (y el roadmap
completo en el repo nuevo). Lo que conviene no re-descubrir:

- **Los alias no se pueden poner a nivel de PAQUETE.** Si
  `luarix_trading.brokers` apuntara a `luarix_exchange.brokers`, sus
  submódulos se cargarían OTRA VEZ desde el `__path__` de la librería con el
  nombre viejo: dos `PaperBroker` distintos, `isinstance` falso entre ellos.
  Por eso los `__init__.py` siguen siendo reales y el alias va módulo a
  módulo (`luarix_trading/_alias.py`).
- **`Side` y `Candle` se REEXPORTAN, no se redefinen.** Un `class Side(Enum)`
  nuevo en `signals.py` haría que `Side.BUY` de un paquete no fuera igual al
  del otro, y las comparaciones fallarían en silencio.
- **El venv de `luarix-orchestator` tiene este repo en editable.** Tras la
  extracción necesita también la librería instalada
  (`pip install --no-deps -e ../luarix-exchange-library`, ya hecho el
  2026-10-14). Cualquier otro entorno que tenga el framework en editable
  necesita lo mismo.
- **Fallo preexistente en orchestator, NO causado por esto:**
  `tests/rpc/test_manual_execution_servicer.py::test_broker_state_snapshot_reflects_filled_position_and_pending_limit_order`
  importa `_advance_broker_clock` de `rpc/manual_execution_servicer.py`, que
  no lo define (solo lo cita en comentarios).
- **Conflicto de merge con `68c2929` de Ramon (2026-10-14).** Ramon cambió
  `luarix_trading/brokers/paper.py` (`PositionExit`, stop entry por vela)
  en paralelo a la extracción. Resuelto así: su parche se aplicó sobre
  `luarix_exchange/brokers/paper.py` de la librería (queda idéntico a su
  versión salvo rutas de import), aquí `paper.py` sigue siendo el alias, sus
  tests de `PaperBroker` se fueron a la librería y su test de `BacktestStats`
  se quedó en `tests/test_stats_on_close.py`. Comprobado: los 165 tests de
  `origin/main` pasan por las rutas viejas contra los alias.
  **A partir de ahora, cualquier cambio a brokers o a `PaperBroker` se hace en
  luarix-exchange-library, no aquí** — si no, cada merge vuelve a chocar.
