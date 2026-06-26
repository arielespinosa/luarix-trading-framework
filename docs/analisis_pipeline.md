# Análisis: Estrategia de Luis vs Implementación del Pipeline

> **Fecha:** 2026-06-26  
> **Fuentes analizadas:** `docs/Estrategia Luis.pdf`, `docs/puntuaciones.md`, `strategy.py`, `pipeline.py`, `models.py`, `app/tradingview/`, `app/brokers/binance.py`

---

## Progreso global estimado: **~63%** ✅

| Área | % completado |
|---|---|
| Infraestructura / indicadores | 90% |
| Detección de estructuras SMC (equal highs/lows, OBs) | 85% |
| Sistema de puntuación | 80% |
| TP dinámico | 80% |
| Gestión de órdenes OCO | 80% |
| Fractal y contexto macro | 85% |
| Gestión de entradas (bloques) | 65% |
| SL dinámico | 20% |
| Pipeline / flujo de control | 60% |
| Dirección de la operación (side) | 10% |
| Uso de StrategyPhase | 0% |

---

## Resumen ejecutivo

Desde el análisis anterior se han resuelto **la mayoría de los bugs críticos** y se han implementado indicadores reales (BB50, Stochastic, divergencias). El sistema ahora tiene lógica real en casi todos los checks del score. Quedan pendientes: el SL dinámico, la dirección derivada del trend, el filtro de bloques por score, y varios problemas de flujo en `pipeline.py`.

---

## 1. Lo que se ha corregido ✅

| Item | Estado anterior | Estado actual |
|---|---|---|
| `tick_broke_fractal` | Contaba 5 ticks | Compara `tick.high > fractal.high or tick.low < fractal.low` ✅ |
| Tercera entrada sizing | 40% (incorrecto) | 30% — corregido ✅ |
| `get_swings` pivot lows | `SwingType.HH` en lows | `SwingType.LL` ✅ |
| `active_entries` indentación | Bug de indentation | Corregido ✅ |
| `get_entry()` null safety | Crashaba con `None` | Guarda con `if self.entry_first_30 and ...` ✅ |
| `reset()` | Reasignaba variable local | Resetea todos los campos del objeto ✅ |
| `STOP_lOSS_BROKED` typo | `BROKED` | `BROKEN` ✅ |
| `ammount_of_entries` typo | `ammount` | `amount` ✅ |
| BB50 hardcodeado a 67 | `last_bb50 = 67` | `bb50(candle_df["close"])` real ✅ |
| Stochastic hardcodeado | `return True` | `stochastic_oscillator(df)` real ✅ |
| `bb50_entry_exist` | Siempre True | Verifica `close <= bb_l` / `close >= bb_u` ✅ |
| OCO IDs no guardados en Entry | Siempre `None` | `entry.oco_list_id`, `oco_tp_order_id`, `oco_sl_order_id` asignados ✅ |
| `exist_equals()` | Siempre True | Filtra por trend y posición respecto al tick ✅ |
| `exist_orderblock()` | Siempre True | Correlaciona con equal level y filtra `ob.mitigated` ✅ |
| Trend derivado de datos reales | Hardcodeado BULLISH | `context.trend` se deriva de `trend_zones` (SMC) ✅ |
| `context.atr` | No existía | Guardado desde `ta.atr()` en IPDA init ✅ |
| Pipeline refactorizado | Globals hardcodeados | `_setup()` + settings + multi-broker ✅ |
| Divergencias | Hardcodeadas True | Detección real de divergencia en K del Stochastic ✅ |

---

## 2. Bugs activos 🔴

### RF-BUG-01 — `on_4h_kline` coloca OCO para entradas NO FILLED

**Archivo:** `pipeline.py:106–134`  
**Problema:** Cuando `context.amount_of_entries > 0`, el bucle itera sobre todas las entradas y llama a `broker.place_oco_order()` **sin comprobar** `entry.status == EntryStatus.FILLED`.  
**Consecuencia:** Intenta colocar OCO sobre órdenes que todavía están en `WAITING` (no ejecutadas en el mercado), lo que provocará error en el broker.  
**Corrección:** Añadir `if entry.status != EntryStatus.FILLED: continue` al inicio del bucle.

---

### RF-BUG-02 — Conflicto de responsabilidad OCO entre dos handlers

**Archivos:** `pipeline.py:106–134` y `pipeline.py:196–213`  
**Problema:** El OCO se coloca en **dos sitios distintos**:
1. En `on_4h_kline` para cada entrada activa en cada tick
2. En `on_order_status_change` cuando una entrada se ejecuta

Esto generará OCO duplicados para la misma entrada. La lógica debería estar **solo** en `on_order_status_change` (cuando la entrada se llena). El bloque en `on_4h_kline` debería actualizar el OCO existente (no crearlo).

---

### RF-BUG-03 — `on_order_status_change` tiene indentación inconsistente

**Archivo:** `pipeline.py:137–213`  
**Problema:** La función carece del guard `if order_status == "FILLED":` visible, y hay inconsistencias en la indentación de los bloques `if/else`. El bloque `else` (línea 179) no cierra correctamente el `if oco_list_id == entry.oco_list_id:`, quedando el código de "nueva entrada ejecutada" dentro del if del OCO existente.  
**Consecuencia:** El handler puede no distinguir correctamente entre "TP/SL ejecutado" vs "nueva entrada ejecutada".

---

### RF-BUG-04 — `calc_stop_loss` tiene placeholder hardcodeado

**Archivo:** `strategy.py:119–123`  
**Problema:** `structure = 10` — valor inventado. El SL real debería ser el último swing contrario (liquidez más próxima) + buffer ATR.  
**Consecuencia:** El SL nunca se calcula correctamente. Actualmente el pipeline usa `stop_loss_percent = 0.10` (porcentaje fijo) en su lugar.

---

### RF-BUG-05 — Firma de `exist_orderblock` no recibe `tick`

**Archivo:** `strategy.py:139` y `strategy.py:214`  
**Problema:** `exist_orderblock(context)` se llama desde `calc_strategy_score` sin el `tick`, pero la firma es `exist_orderblock(tick: Candle, context: StrategyContext)`.  
**Consecuencia:** `TypeError` en runtime al calcular el score.

---

## 3. Gaps funcionales pendientes 🟡

### RF-GAP-01 — Side hardcodeado a SELL

**Archivo:** `pipeline.py:102`  
**Problema:** `side = Side.SELL` — no se deriva del trend.  
**Requerido:** `side = Side.BUY if context.trend == Trend.BULLISH else Side.SELL`  
**Impacto:** El sistema solo opera en corto incluso en tendencias alcistas.

---

### RF-GAP-02 — Número de bloques no filtrado por score

**Archivos:** `pipeline.py:103`, `strategy.py:75–99`  
**Requerido por estrategia:**
- Score 50–64: 2 bloques (`first_30` + `entry_40`)
- Score 80+: 3 bloques

**Actualmente:** Siempre crea los 3 bloques independientemente del score.  
**Corrección:** Pasar `score` a `create_entries` y condicionar la tercera entrada.

---

### RF-GAP-03 — SL dinámico no implementado

**Archivo:** `strategy.py:119–123`, `pipeline.py:113–114`  
**Problema:** `calc_stop_loss(context)` tiene `structure = 10` hardcodeado. El pipeline usa `stop_loss_percent = 0.10` como fallback.  
**Requerido:** `SL = último_swing_contrario - (ATR × ATR_FACTOR)` para longs; `SL = último_swing_contrario + (ATR × ATR_FACTOR)` para shorts.  
**Nota:** `context.atr` ya existe y se actualiza. Solo falta calcular el swing de referencia.

---

### RF-GAP-04 — `tick.is_closed` no verificado

**Archivo:** `pipeline.py:97–99`  
**Problema:** Hay un comentario `# Poner if tick.is_closed == True: si se opera solamente a vela cerrada` pero no está implementado.  
**Impacto:** El score y las entradas se evalúan con velas parciales (en formación), lo que produce señales prematuras y falsas.  
**Corrección:** `if not tick.is_closed: return` antes del bloque de scoring.

---

### RF-GAP-05 — `StrategyPhase` definida pero sin uso

**Archivo:** `models.py:18–26`  
**Problema:** El enum existe con 8 fases pero `context.phase` nunca se actualiza ni se lee en el pipeline.  
**Impacto:** No se puede rastrear en qué fase está la estrategia. El log de CSV no registra la fase.  
**Nota:** Esto es de menor prioridad para backtesting, más relevante para producción.

---

### RF-GAP-06 — Daily IPDA se refetch en cada tick de 4H

**Archivo:** `pipeline.py:94–95`  
**Problema:** `get_historical_candles(...)` se llama en **cada tick de 4H** cuando no hay entradas, no solo cuando cambia la vela diaria.  
**Impacto:** Latencia innecesaria y posible rate-limiting de la API.  
**Corrección:** Comparar `context.last_daily_candle_datetime` con la fecha actual antes de refrescar.

---

### RF-GAP-07 — `get_trend(df)` stub no utilizado

**Archivo:** `strategy.py:55–56`  
**Problema:** La función devuelve `Trend.BULLISH` siempre. No se usa en el pipeline porque el trend ahora proviene de `context.trend` (via `trend_zones`).  
**Impacto:** Bajo — no se usa. Pero genera confusión. Eliminar o implementar como trend manual override.

---

### RF-GAP-08 — `FairValueGap` comentado en el contexto

**Archivo:** `models.py:95`  
**Problema:** `#fair_value_gaps: List[FairValueGap] = field(...)` comentado. El SMCIndicator ya los detecta.  
**Impacto:** Los FVGs no se integran en el contexto ni en el score, perdiendo una señal de confluencia.

---

## 4. Calidad de código 🔵

### RF-MEJORA-01 — Score threshold temporal en pipeline

**Archivo:** `pipeline.py:100`  
```python
if score > 20:  # TODO: change to 50 (20 for test)
```
Pendiente cambiar a 50 cuando se complete el sistema de scoring.

### RF-MEJORA-02 — `feed.stop()` al final de `main()` en lugar de `feed.wait()`

**Archivo:** `pipeline.py:223`  
`feed.stop()` mata el feed inmediatamente tras arrancarlo. Debería ser `feed.wait()` para mantenerlo corriendo.

### RF-MEJORA-03 — `update_order()` y `update_oco()` incompletos en el broker

**Archivo:** `app/brokers/binance.py`  
Ambos métodos tienen implementación parcial con variables undefined. No son críticos ahora pero necesarios para actualizar TP dinámicamente via OCO.

---

## 5. Resumen de tareas por prioridad

### 🔴 Alta — Bugs que impiden funcionamiento correcto

| ID | Tarea | Archivo |
|---|---|---|
| RF-BUG-01 | En el bucle de `on_4h_kline`, saltar entradas que no sean `ENTRY_FILLED` | `pipeline.py:106` |
| RF-BUG-02 | Unificar la lógica OCO: solo crear en `on_order_status_change`; en `on_4h_kline` solo actualizar | `pipeline.py` |
| RF-BUG-03 | Arreglar indentación y estructura `if/else` de `on_order_status_change` | `pipeline.py:137` |
| RF-BUG-05 | Corregir llamada `exist_orderblock(context)` → `exist_orderblock(tick, context)` en `calc_strategy_score` | `strategy.py:214` |

### 🟠 Media-Alta — Gaps que hacen el sistema incompleto funcionalmente

| ID | Tarea | Archivo |
|---|---|---|
| RF-GAP-01 | Derivar `side` de `context.trend` en vez de hardcodearlo | `pipeline.py:102` |
| RF-GAP-02 | Filtrar número de bloques por score (50–64: 2; 80+: 3) | `pipeline.py:103`, `strategy.py` |
| RF-GAP-03 | Implementar SL dinámico: `último swing contrario - ATR × factor` | `strategy.py:119` |
| RF-GAP-04 | Añadir `if not tick.is_closed: return` antes del scoring | `pipeline.py:97` |

### 🟡 Media-Baja — Mejoras de comportamiento

| ID | Tarea | Archivo |
|---|---|---|
| RF-GAP-06 | Refrescar IPDA solo cuando cambia la vela diaria (usar `context.last_daily_candle_datetime`) | `pipeline.py:94` |
| RF-GAP-07 | Eliminar `get_trend()` stub o convertirlo en override manual | `strategy.py:55` |
| RF-GAP-08 | Descomentar `fair_value_gaps` en `StrategyContext` e integrar en score | `models.py:95` |
| RF-MEJORA-01 | Cambiar threshold de score de 20 a 50 | `pipeline.py:100` |
| RF-MEJORA-02 | Cambiar `feed.stop()` → `feed.wait()` en `main()` | `pipeline.py:223` |

### 🔵 Baja — Calidad y completitud

| ID | Tarea | Archivo |
|---|---|---|
| RF-GAP-05 | Usar `StrategyPhase` para controlar el flujo y registrarlo en el log | `models.py`, `pipeline.py` |
| RF-MEJORA-03 | Completar `update_order()` y `update_oco()` en el broker | `app/brokers/binance.py` |
