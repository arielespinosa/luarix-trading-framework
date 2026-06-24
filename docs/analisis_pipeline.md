# Análisis: Estrategia de Luis vs Implementación del Pipeline

> **Fecha:** 2026-06-24  
> **Fuentes analizadas:** `docs/Estrategia Luis.pdf`, `docs/puntuaciones.md`, `strategy.py`, `pipeline.py`, `models.py`

---

## Resumen ejecutivo

El pipeline tiene la arquitectura correcta y los flujos principales están reconocibles, pero la mayoría de las funciones de lógica estratégica son **stubs** (devuelven valores hardcodeados) y hay **varios bugs críticos** que harían crashear o comportarse mal al sistema en producción. A continuación se detallan todos los hallazgos organizados por severidad y área.

---

## 1. La estrategia documentada (referencia)

### Flujo de análisis por timeframes

| Nivel | Timeframe | Propósito |
|---|---|---|
| Macro | Anual / Semestral | Dirección institucional dominante |
| Estructura | Mensual | Order Blocks, zonas de oferta/demanda |
| Operativo | Diario | Equal highs/lows, fractales relevantes, liquidez cercana |
| Entrada | 4H e inferior | Confluencias para entrar |

### Sistema de puntuación (0–100)

| Componente | Puntos |
|---|---|
| Equal highs/lows diarios | 30 |
| Order Block | 20 |
| Divergencia (stochastic) | 15 |
| BB50 (banda superior/inferior) | 10 |
| Stochastic overbought/oversold | 5 |
| **Total máximo** | **80** |

**Reglas de operación por score:**
- **0–49**: No operar
- **50–64**: Solo primera + segunda entrada (30% + 40%)
- **80+**: Entrada completa (tres bloques: 30% + 40% + 30%)

### Gestión de entradas (bloque)

- **Primer bloque (30%)** — entrada inicial
- **Segundo bloque (40%)** — confirmación
- **Tercer bloque (30%)** — continuación

### Stop Loss
- **Dinámico**, nunca fijo por porcentaje
- Basado en: estructura de mercado + zonas de liquidez + fractales + buffer ATR
- Fórmula conceptual: `SL = invalidación_estructura + (ATR × factor)`

### Take Profit
- **Dinámico**: último swing high (en longs) o swing low (en shorts)
- Limitado por banda BB50 opuesta si el swing supera esa zona

---

## 2. Estado actual del pipeline

### ✅ Implementado correctamente

| Componente | Archivo | Notas |
|---|---|---|
| Obtención de alto/bajo anual y semestral | `market_data.py` | Funciona vía Binance |
| Inicialización de estructuras SMC/IPDA | `strategy.py:57` | Usa `SMCIndicator`, popula `equal_highs`, `equal_lows`, `order_blocks`, `bos`, `choch` |
| Creación de 3 entradas escalonadas | `strategy.py:71` | Coloca órdenes límite en broker |
| Registro CSV de eventos del pipeline | `pipeline_logger.py` | Log de ENTRY_PLACED, ENTRY_FILLED, TP/SL ejecutado |
| Contexto estratégico (`StrategyContext`) | `models.py:70` | Estructura de datos correcta |
| Flujo general del pipeline | `pipeline.py` | Handlers de kline y executionReport bien separados |

---

## 3. Bugs críticos 🔴

Estos pueden producir crashes o comportamientos completamente incorrectos en producción.

### RF-BUG-01 — `StrategyContext.reset()` no funciona

**Archivo:** `models.py:134`  
**Problema:** El método hace `self = StrategyContext()` que solo reasigna la variable local, nunca modifica el objeto real.  
**Consecuencia:** Después de que un trade cierra, el context nunca se limpia → el sistema no vuelve a buscar entradas.  
**Corrección:** Resetear los campos del objeto, p.ej. `self.entry_first_30 = None`, etc., o usar `__init__` explícito.

---

### RF-BUG-02 — `StrategyContext.get_entry()` crashea si hay entradas `None`

**Archivo:** `models.py:123`  
**Problema:** Accede directamente a `self.entry_first_30.client_order_id` sin comprobar si la entrada existe.  
**Consecuencia:** `AttributeError` si alguna de las 3 entradas no fue creada (p.ej. en modos con solo 2 bloques por score bajo).  
**Corrección:** Guardar con `if self.entry_first_30 and ...`.

---

### RF-BUG-03 — Error de indentación en `active_entries`

**Archivo:** `models.py:110`  
**Problema:** El `total += 1` tiene indentación incorrecta, está fuera del `if`.  
**Consecuencia:** `active_entries` siempre cuenta todas las entradas, nunca solo las FILLED.  
**Corrección:** Indentar correctamente bajo el `if entry.status == EntryStatus.FILLED`.

---

### RF-BUG-04 — Los IDs del OCO nunca se guardan en `Entry`

**Archivo:** `pipeline.py:133–148`  
**Problema:** Después de `broker.place_oco_order()` se guardan `tp_ack` y `sl_ack` en el entry, pero **no** `entry.oco_list_id`, `entry.oco_tp_order_id`, ni `entry.oco_sl_order_id`.  
**Consecuencia:** La condición `if oco_list_id == entry.oco_list_id` (línea 104) **nunca es `True`** porque `entry.oco_list_id` es siempre `None`. El sistema jamás detecta que se ejecutó el TP o el SL.  
**Corrección:** Extraer los IDs de `tp_ack.raw` y `sl_ack.raw` y asignarlos al entry tras colocar el OCO.

---

### RF-BUG-05 — `tick_broke_fractal` para el pipeline después de 5 ticks

**Archivo:** `strategy.py:24–27`  
**Problema:** Usa un contador global que llega a 5, devuelve `True`, y el feed se detiene. No evalúa el fractal real.  
**Consecuencia:** El pipeline **siempre para a los 5 minutos** (5 ticks de 1m) independientemente del precio.  
**Corrección:** Comparar el precio actual con `fractal.high` y `fractal.low` para determinar si fue roto.

---

### RF-BUG-06 — Tercera entrada usa 40% en lugar de 30%

**Archivo:** `strategy.py:92`  
**Problema:** `calc_quantity(price, capital, 0.4)` — debería ser `0.3` para la tercera entrada.  
**Consecuencia:** El sizing total es 30% + 40% + 40% = 110% del capital, lo cual es un error de gestión de riesgo.

---

### RF-BUG-07 — `get_swings` asigna `SwingType.HH` a los pivot lows

**Archivo:** `strategy.py:48`  
**Problema:** En la rama de "Pivot Low", se crea `Pivot(bar_index=i, swing_type=SwingType.HH)` en lugar de `SwingType.LL`.  
**Consecuencia:** `update_take_proffit` no distingue correctamente highs de lows al buscar el TP.

---

### RF-BUG-08 — Firma incorrecta de `update_take_proffit` en el pipeline

**Archivo:** `pipeline.py:121` vs `strategy.py:99`  
**Problema:** El pipeline llama `update_take_proffit(broker, entry, context.start)` pero la función espera `(candle_df: pd.DataFrame, entry: Entry)`.  
**Consecuencia:** `TypeError` en runtime cuando se intenta actualizar el TP tras un fill.

---

## 4. Stubs — lógica no implementada 🟠

Funciones que existen pero devuelven valores hardcodeados en lugar de calcular la respuesta real.

### RF-STUB-01 — `get_trend()` siempre retorna BULLISH

**Archivo:** `strategy.py:53`  
**Problema:** Devuelve `Trend.BULLISH` sin analizar datos de mercado.  
**Impacto:** La dirección de las operaciones nunca cambia. En mercado bajista el sistema seguiría tomando longs.

---

### RF-STUB-02 — Oscilador Stochastic hardcodeado

**Archivos:** `strategy.py:121–128`  
**Problema:** `is_stochastic_oscillator_in_over_sell()`, `is_stochastic_oscillator_in_over_buy()`, `stochastic_oscillator_have_divergence()` retornan siempre `True`.  
**Impacto:** El score siempre suma los 20 puntos de stochastic y los 15 de divergencia sin condición real. El sistema entra en trades que no cumplen estos filtros.

---

### RF-STUB-03 — BB50 hardcodeado en `update_take_proffit`

**Archivo:** `strategy.py:109`  
**Problema:** `last_bb50 = 67` — valor inventado. No calcula las Bollinger Bands reales.  
**Impacto:** El TP se calcula incorrectamente para cualquier activo que no opere cerca de 67.

---

### RF-STUB-04 — `bb50_entry_exist` siempre retorna True

**Archivo:** `strategy.py:130`  
**Problema:** La lógica real está comentada. Siempre retorna `True`.  
**Impacto:** Suma 10 puntos al score sin verificar si el precio está cerca de la banda BB50.

---

## 5. Gaps funcionales — lo que falta según la estrategia 🟡

Funcionalidad que está en la documentación pero no existe en el código.

### RF-GAP-01 — El side de la operación no se deriva del trend

**Archivo:** `pipeline.py:81`  
**Problema:** `side = Side.SELL` hardcodeado.  
**Requerido:** Si `context.trend == BULLISH` → `Side.BUY`. Si `BEARISH` → `Side.SELL`.

---

### RF-GAP-02 — El número de bloques no se filtra por score

**Archivo:** `pipeline.py:76–83` y `strategy.py:71`  
**Requerido por estrategia:**
- Score 50–64: solo 2 bloques (30% + 40%), no crear el tercero
- Score 80+: los 3 bloques

**Actualmente:** `create_entries` siempre crea los 3 bloques independientemente del score.

---

### RF-GAP-03 — SL dinámico basado en estructura/ATR

**Archivo:** `pipeline.py:132–133`  
**Problema:** `stop_loss_percent = 0.10` y `stop_limit_percent = 0.12` — porcentajes fijos del precio.  
**Requerido:** SL dinámico calculado a partir de la estructura de mercado (último swing + buffer ATR). Nunca porcentaje fijo.

---

### RF-GAP-04 — `StrategyPhase` definida pero nunca usada

**Archivo:** `models.py:14`  
**Problema:** El enum `StrategyPhase` tiene 8 fases (WAIT_TREND, WAIT_BOS, WAIT_PULLBACK, etc.) y el campo `phase` existe en `StrategyContext`, pero el pipeline nunca actualiza ni lee esta fase.  
**Requerido:** El pipeline debería avanzar por fases antes de crear entradas (confirmar BOS → pullback → OB → confirmación).

---

### RF-GAP-05 — Análisis de timeframe mensual no implementado

**Requerido por estrategia:** Mapear Order Blocks en timeframe mensual para identificar zonas institucionales de Supply/Demand.  
**Actualmente:** Solo se analiza con `SMCIndicator` sobre el timeframe 1m o el diario. No hay análisis mensual explícito.

---

### RF-GAP-06 — Fractal manual no se pasa al checker `tick_broke_fractal`

**Archivo:** `pipeline.py:67–68` vs `strategy.py:24`  
**Problema:** El fractal manual (high=60000, low=47000) se define en `pipeline.py` pero `tick_broke_fractal(tick)` solo recibe el tick, no el fractal.  
**Requerido:** Pasar el fractal a la función para que pueda comparar `tick.high > fractal.high` o `tick.low < fractal.low`.

---

### RF-GAP-07 — `FairValueGap` comentado en el contexto

**Archivo:** `models.py:84`  
**Problema:** `#fair_value_gaps: List[FairValueGap] = field(...)` está comentado.  
**Requerido:** Los FVG son una señal de confluencia relevante en la estrategia SMC. Descomentar e integrar en el score o en la selección de precio de entrada.

---

### RF-GAP-08 — No se valida que el tick es una vela cerrada antes de operar

**Archivo:** `pipeline.py:58–84`  
**Problema:** Se procesa cada tick de 1m independientemente de si la vela está cerrada (`tick.is_closed`). El score y las entradas se evalúan con velas parciales.  
**Requerido:** Solo calcular score y crear entradas cuando `tick.is_closed == True`.

---

### RF-GAP-09 — `update_take_proffit` se llama también en el bloque de "no entries"

**Archivo:** `pipeline.py:131` (dentro del bloque `else` de `luis_strategy_detect_order_status_change`)  
**Problema:** El TP inicial se calcula al momento del fill, pero en `luis_strategy_4h_operative` el TP ya se actualiza en cada tick cuando hay entradas activas. El call en el handler de orden puede ser redundante o usar datos obsoletos.

---

## 6. Calidad de código 🔵

Mejoras que no impactan la estrategia pero sí la mantenibilidad.

### RF-MEJORA-01 — Typo en `EntryStatus.STOP_lOSS_BROKED`
**Archivo:** `models.py:28`  
El nombre mezcla mayúsculas/minúsculas y tiene "BROKED" en lugar de "BROKEN". Afecta legibilidad y búsquedas en el CSV de logs.

### RF-MEJORA-02 — `ammount_of_entries` tiene typo
**Archivo:** `models.py:96`  
Debería ser `amount_of_entries`. Es un campo que se usa en `pipeline.py:70`.

### RF-MEJORA-03 — `candle_df` usa `global` innecesariamente en el handler
**Archivo:** `pipeline.py:53`  
El DataFrame se modifica in-place con `pd.concat`, pero la variable global se puede gestionar con mejor encapsulamiento (p.ej. dentro de `StrategyContext`).

### RF-MEJORA-04 — `daily_candle_df` se refetch en cada tick sin entradas
**Archivo:** `pipeline.py:76`  
`broker.market_data_provider.get_historical_candles(...)` se llama en **cada tick de 1m** cuando no hay entradas activas. Costoso en latencia y rate-limits. Sería mejor refetch solo en la primera vela de cada día o cada N ticks.

---

## 7. Resumen de tareas por prioridad

### 🔴 Prioridad Alta — Bugs que impiden funcionamiento correcto

| ID | Tarea |
|---|---|
| RF-BUG-01 | Arreglar `StrategyContext.reset()` |
| RF-BUG-02 | Proteger `get_entry()` contra entradas `None` |
| RF-BUG-03 | Corregir indentación en `active_entries` |
| RF-BUG-04 | Guardar `oco_list_id`, `oco_tp_order_id`, `oco_sl_order_id` en `Entry` tras colocar el OCO |
| RF-BUG-05 | Implementar `tick_broke_fractal` real (comparar con `fractal.high/low`) |
| RF-BUG-06 | Corregir tercera entrada a 30% (no 40%) |
| RF-BUG-07 | Corregir `SwingType.HH` → `SwingType.LL` en pivot lows de `get_swings` |
| RF-BUG-08 | Corregir firma de `update_take_proffit` en `pipeline.py` |

### 🟠 Prioridad Media — Stubs que hacen el sistema no operativo realmente

| ID | Tarea |
|---|---|
| RF-STUB-01 | Implementar `get_trend()` con lógica real de mercado |
| RF-STUB-02 | Implementar Stochastic Oscillator real (sobrecompra/sobreventa + divergencias) |
| RF-STUB-03 | Implementar BB50 real en `update_take_proffit` |
| RF-STUB-04 | Implementar `bb50_entry_exist` real (descomentar lógica existente) |

### 🟡 Prioridad Media-Baja — Gaps de la estrategia

| ID | Tarea |
|---|---|
| RF-GAP-01 | Derivar `side` desde `context.trend` en lugar de hardcodearlo |
| RF-GAP-02 | Filtrar número de bloques por score (50–64: 2 bloques; 80+: 3 bloques) |
| RF-GAP-03 | Implementar SL dinámico basado en estructura + ATR |
| RF-GAP-04 | Usar `StrategyPhase` para controlar el flujo del pipeline |
| RF-GAP-05 | Añadir análisis de timeframe mensual |
| RF-GAP-06 | Pasar fractal a `tick_broke_fractal` |
| RF-GAP-07 | Descomenter e integrar `FairValueGap` en el contexto |
| RF-GAP-08 | Filtrar operaciones solo en velas cerradas (`tick.is_closed`) |

### 🔵 Mejoras de calidad

| ID | Tarea |
|---|---|
| RF-MEJORA-01 | Renombrar `STOP_lOSS_BROKED` → `STOP_LOSS_BROKEN` |
| RF-MEJORA-02 | Renombrar `ammount_of_entries` → `amount_of_entries` |
| RF-MEJORA-03 | Mover `candle_df` al `StrategyContext` |
| RF-MEJORA-04 | Cachear `daily_candle_df`, no refetch en cada tick |
