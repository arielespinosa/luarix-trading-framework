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
