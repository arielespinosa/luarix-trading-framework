"""Chequeo de cobertura completa de velas para `compile_strategy`
(`workflows/execution/compile.py`) -- paradigma deliberadamente distinto de
`services.py::ensure_coverage` (que diffea vela por vela y rellena solo los
huecos): acá se calcula cuántas velas se ESPERAN en un rango (sin traer nada
a memoria) y se compara contra un `count()` barato; si no coincide, se trae
el rango COMPLETO de una sola vez y se hace upsert -- más simple, pedido
explícito del usuario en vez de intentar diffear qué falta exactamente.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone as dt_timezone

from app.brokers.market_data.provider import DataFormat

from brokers.models import BrokerAccount
from core.choices import TimeframeChoices
from marketdata.models import Candle
from marketdata.partition_utils import partition_key
from marketdata.services import aware, bulk_upsert_candles, instantiate_broker

# Duración fija de cada timeframe -- ausente a propósito: "1M" (única
# duración VARIABLE, 28-31 días), ver `_month_step_count` abajo. El conteo
# está ANCLADO al timestamp real de `start` (no a un límite de calendario
# tipo "domingo"/"1ro del mes") -- ej. start=2000-01-01 04:30 UTC con tf=1h
# espera velas en 04:30, 05:30, 06:30... la vela real, no una grilla
# canónica. Para todos estos (incluido "1w", que a diferencia de "1M" SÍ
# tiene duración fija -- 7 días siempre son 7 días), restar `datetime`s ya
# es exacto ante años bisiestos (un día siempre son 86400s en este modelo)
# -- no hace falta el módulo `calendar` para estos casos, solo para "1M".
_TIMEFRAME_DURATIONS: dict[str, timedelta] = {
    TimeframeChoices.S1: timedelta(seconds=1),
    TimeframeChoices.M1: timedelta(minutes=1),
    TimeframeChoices.M3: timedelta(minutes=3),
    TimeframeChoices.M5: timedelta(minutes=5),
    TimeframeChoices.M15: timedelta(minutes=15),
    TimeframeChoices.M30: timedelta(minutes=30),
    TimeframeChoices.H1: timedelta(hours=1),
    TimeframeChoices.H2: timedelta(hours=2),
    TimeframeChoices.H4: timedelta(hours=4),
    TimeframeChoices.H6: timedelta(hours=6),
    TimeframeChoices.H8: timedelta(hours=8),
    TimeframeChoices.H12: timedelta(hours=12),
    TimeframeChoices.D1: timedelta(days=1),
    TimeframeChoices.D3: timedelta(days=3),
    TimeframeChoices.W1: timedelta(weeks=1),
}


def _add_one_month(value: datetime) -> datetime:
    """`value` + 1 mes calendario, preservando día/hora reales de `value`
    (el ancla es el timestamp real, no el 1ro del mes) -- si el mes destino
    no tiene ese día (ej. 31 de enero -> febrero), se recorta al último día
    válido de ese mes vía `calendar.monthrange` (mismo criterio que
    `dateutil.relativedelta`/la mayoría de librerías financieras)."""
    year = value.year + (value.month // 12)
    month = value.month % 12 + 1
    _, days_in_target_month = calendar.monthrange(year, month)
    day = min(value.day, days_in_target_month)
    return value.replace(year=year, month=month, day=day)


def _month_step_count(start: datetime, end: datetime) -> int:
    """Cantidad de velas mensuales esperadas en `[start, end]`, contando
    hacia adelante desde `start` (no desde el 1ro de un mes) un mes
    calendario a la vez con `_add_one_month` -- único caso donde
    `expected_candle_count` no puede ser una simple resta de `datetime`s,
    porque un "mes" no es una duración fija."""
    count = 0
    candidate = start
    while candidate <= end:
        count += 1
        candidate = _add_one_month(candidate)
    return count


def expected_candle_count(timeframe: str, start: datetime, end: datetime) -> int:
    """Cantidad de velas que DEBERÍAN existir en `[start, end]` (ambos
    extremos inclusive), ANCLADAS al timestamp real de `start` -- cálculo
    cerrado O(1) (salvo "1M", que itera mes a mes -- igual sin materializar
    ningún candle real), nunca trae el rango completo a memoria."""
    start, end = aware(start), aware(end)
    if start > end:
        return 0
    if timeframe == TimeframeChoices.MONTH1:
        return _month_step_count(start, end)
    duration = _TIMEFRAME_DURATIONS[timeframe]
    return int((end - start) // duration) + 1


def candles_duration(timeframe: str, count: int) -> timedelta:
    """Duración total de `count` velas de `timeframe` -- usado para extender
    un `start` hacia ATRÁS (warm-up de indicadores/SMC, ver
    `workflows/execution/warmup.py` y `compile_strategy`), la operación
    inversa de `expected_candle_count` (que cuenta velas DENTRO de un rango
    ya fijo). "1M" y las 3 sintéticas (3M/6M/12M, ver
    `marketdata/synthetic_timeframes.py`) no tienen duración fija -- se
    aproximan a 30 días/mes, suficiente para un buffer de warm-up (no
    necesita ser exacto al día; de sobra o de menos por un par de días es
    irrelevante frente a pedir, ej., 200 velas mensuales de historia)."""
    if count <= 0:
        return timedelta(0)
    if timeframe == TimeframeChoices.MONTH1:
        return timedelta(days=30) * count
    from marketdata.synthetic_timeframes import _MONTHS_PER_PERIOD

    if timeframe in _MONTHS_PER_PERIOD:
        return timedelta(days=30) * _MONTHS_PER_PERIOD[timeframe] * count
    return _TIMEFRAME_DURATIONS[timeframe] * count


_EPOCH = datetime(1970, 1, 1, tzinfo=dt_timezone.utc)


def last_closed_period_end(timeframe: str, now: datetime) -> datetime:
    """El fin del último período de `timeframe` que YA CERRÓ antes de `now`
    -- nunca `now` literal. `now` casi siempre cae DENTRO de un período
    todavía en curso (la vela más reciente aún no cerró en ningún broker
    real), así que pedir cobertura hasta `now` exige una vela que no puede
    existir todavía -- exactamente el bug real que esto arregla (ver
    `PaperBacktestRunner.run()`, que antes pasaba `end=timezone.now()` tal
    cual a `compile_strategy`, fallando la validación de cobertura SIEMPRE,
    no por un dato faltante real).

    "El inicio del período en curso" (todavía sin cerrar) es, por
    definición, el mismo instante que "el fin del último período cerrado"
    -- los períodos son contiguos, sin huecos. Para timeframes de duración
    fija, se ancla a EPOCH (no a ningún `start` de referencia, a diferencia
    de `expected_candle_count`): coincide con los límites reales de vela de
    cualquier broker estándar (4h cierra en 00/04/08/12/16/20 UTC, 1d en
    00:00 UTC, ambos ya alineados a época). "1M" (única duración variable)
    ancla a calendario real vía el primer día del mes, mismo criterio que
    `_add_one_month`."""
    now = aware(now)
    if timeframe == TimeframeChoices.MONTH1:
        current_period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return current_period_start
    duration = _TIMEFRAME_DURATIONS[timeframe]
    periods_elapsed = (now - _EPOCH) // duration
    return _EPOCH + periods_elapsed * duration


def last_closed_candle_open(timeframe: str, now: datetime) -> datetime:
    """El `open_time` de la última vela que YA CERRÓ de verdad.

    Es un período ENTERO antes que `last_closed_period_end`, y la diferencia
    es la que importa: esa función devuelve el INSTANTE en que cerró el último
    período, que es exactamente el `open_time` de la vela que está formándose
    AHORA MISMO. Usarla como tope inclusivo de un rango de `open_time` -- que
    es como la usaba `PaperBacktestRunner` -- exige por tanto una vela que
    todavía no existe.

    El fallo real: un backtest lanzado a las 14:44 pedía cobertura hasta las
    12:00, o sea incluyendo la vela de 12:00-16:00 sin cerrar, y la validación
    respondía "hay 1291 de 1292 esperadas". Nunca por un dato realmente
    ausente: por pedir el futuro.

    Segundo motivo, igual de importante: algunos exchanges (Bitunix entre
    ellos) SÍ devuelven la vela en curso, con valores parciales. Sin este
    retroceso acabaría guardada como si fuera definitiva y el backtest cerraría
    sobre una vela incompleta.

    "1M" retrocede por calendario, no por 30 días fijos."""
    fin_periodo = last_closed_period_end(timeframe, now)
    if timeframe == TimeframeChoices.MONTH1:
        # El 1ro del mes anterior al del período en curso.
        mes_previo = fin_periodo - timedelta(days=1)
        return mes_previo.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return fin_periodo - _TIMEFRAME_DURATIONS[timeframe]


def has_complete_coverage(provider: str | None, symbol: str, timeframe: str, start: datetime, end: datetime) -> bool:
    """`count()` barato contra `Candle` (poda de partición automática por
    `provider_symbol` cuando se conoce el proveedor) comparado contra
    `expected_candle_count` -- nunca trae ninguna fila/fecha a memoria, a
    diferencia de `ensure_coverage`.

    `timeframe` sintético (3M/6M/12M, ver `marketdata/synthetic_timeframes.py`)
    delega directo a la cobertura de "1M" -- con esa cobertura completa,
    `get_or_build_history` siempre puede resamplear cualquier período
    pedido, así que no hace falta (ni tiene sentido) un
    `expected_candle_count` propio para estas tres."""
    from marketdata.synthetic_timeframes import is_synthetic_timeframe

    if is_synthetic_timeframe(timeframe):
        return has_complete_coverage(provider, symbol, TimeframeChoices.MONTH1, start, end)

    start, end = aware(start), aware(end)
    expected = expected_candle_count(timeframe, start, end)
    if expected == 0:
        return True
    filters: dict = {"interval_code": timeframe, "time__range": (start, end)}
    if provider:
        filters["provider_symbol"] = partition_key(provider, symbol)
    else:
        filters["symbol"] = symbol
    actual = Candle.objects.filter(**filters).count()
    return actual >= expected


def last_cached_candle_open(provider: str | None, symbol: str, timeframe: str, upto: datetime) -> datetime | None:
    """El `open_time` de la vela más reciente que YA ESTÁ en la base para
    este `(provider, symbol, timeframe)`, sin pasar de `upto`. `None` si no
    hay ninguna.

    Sirve para acotar un backtest a lo que REALMENTE existe en vez de a lo que
    el reloj dice que debería existir. Un proveedor puede ir por detrás del
    reloj por muchos motivos legítimos --acaba de cerrar la vela y aún no la
    publica, su histórico llega hasta cierta fecha, la descarga trajo hasta
    donde pudo-- y ninguno de ellos debería invalidar una corrida sobre los
    meses que sí están completos."""
    filtros: dict = {"interval_code": timeframe, "time__lte": aware(upto)}
    if provider:
        filtros["provider_symbol"] = partition_key(provider, symbol)
    else:
        filtros["symbol"] = symbol
    return Candle.objects.filter(**filtros).order_by("-time").values_list("time", flat=True).first()


def ensure_full_coverage(broker_account: BrokerAccount, symbol: str, timeframe: str, start: datetime, end: datetime) -> None:
    """Si ya está completo, no-op. Si no, UNA sola llamada al broker por
    todo `[start, end]` (no por huecos individuales) y upsert vía
    `bulk_upsert_candles` (ya existe -- aunque su nombre dice "bulk" hace
    `update_or_create` fila por fila; se deja así, un `bulk_create(...,
    update_conflicts=True)` real es una mejora de performance aparte, no
    pedida acá).

    Si `broker_account.broker == PAPER` no hay de dónde traer datos nuevos
    -- mismo criterio que `ensure_coverage`, no-op silencioso. El caller
    (`workflows/execution/compile.py::compile_strategy`) es quien decide si
    seguir incompleto tras esto es un error bloqueante -- ya evita llamar
    esta función para cuentas PAPER de entrada cuando puede, así que este
    no-op es solo una salvaguarda defensiva, no el camino esperado.

    `timeframe` sintético (3M/6M/12M) delega directo a asegurar "1M" --
    nunca se le pide a un broker un intervalo que no existe."""
    from marketdata.synthetic_timeframes import is_synthetic_timeframe

    if is_synthetic_timeframe(timeframe):
        ensure_full_coverage(broker_account, symbol, TimeframeChoices.MONTH1, start, end)
        return

    provider = broker_account.broker_id.lower()
    start, end = aware(start), aware(end)
    if has_complete_coverage(provider, symbol, timeframe, start, end):
        return
    if broker_account.broker_id == "PAPER":
        return

    broker = instantiate_broker(broker_account)
    df = broker.market_data_provider.get_historical_candles(
        symbol, interval=timeframe, start=start, end=end, format=DataFormat.OHLCV
    )
    if df is not None and not df.empty:
        bulk_upsert_candles(provider, symbol, timeframe, df)
