"""Temporalidades sintéticas 3M/6M/12M -- ningún broker real (Binance,
Bitunix) ofrece un intervalo nativo por encima de "1M". Se construyen
agregando (resample) las velas "1M" que `marketdata.Candle` ya cachea. Único
módulo con la lógica real de agregación/caché -- los puntos de lectura/
cobertura ya existentes (`marketdata/services.py`, `marketdata/coverage.py`)
solo delegan acá cuando el timeframe pedido es uno de estos tres, ver el plan.

Anclaje de período: CALENDARIO estándar -- trimestres Ene-Mar/Abr-Jun/
Jul-Sep/Oct-Dic, semestres Ene-Jun/Jul-Dic, años Ene-Dic -- mismo criterio
que el precedente ya existente `app/data_downloader.py::resample_from_months`.
Deliberadamente DISTINTO del anclaje "al timestamp real de start" que usa
`marketdata/coverage.py::expected_candle_count` para contar velas de "1M" --
son preguntas distintas ("¿a qué trimestre pertenece esta vela?" vs.
"¿cuántas velas hay en un rango arbitrario?").
"""

from __future__ import annotations

import calendar
from datetime import datetime

import pandas as pd
from django.utils import timezone as dj_timezone

from core.choices import TimeframeChoices
from marketdata.models import Candle
from marketdata.partition_utils import partition_key
from marketdata.services import aware, bulk_upsert_candles, dedupe_candles_by_time

SYNTHETIC_TIMEFRAMES: frozenset[str] = frozenset(
    {TimeframeChoices.MONTH3, TimeframeChoices.MONTH6, TimeframeChoices.MONTH12}
)
_MONTHS_PER_PERIOD: dict[str, int] = {
    TimeframeChoices.MONTH3: 3,
    TimeframeChoices.MONTH6: 6,
    TimeframeChoices.MONTH12: 12,
}
_COLUMNS = ["date", "open", "high", "low", "close", "volume", "close_time"]


def is_synthetic_timeframe(timeframe: str) -> bool:
    return timeframe in SYNTHETIC_TIMEFRAMES


def _add_months(value: datetime, months: int) -> datetime:
    """`value` + `months` meses calendario, preservando día/hora reales de
    `value` y recortando al último día válido del mes destino si hace falta
    (ej. 31 de enero + 1 mes -> 28/29 de febrero) -- generaliza
    `marketdata/coverage.py::_add_one_month` a N meses de una sola vez, en
    vez de llamarla N veces."""
    total_months = value.month - 1 + months
    year = value.year + total_months // 12
    month = total_months % 12 + 1
    _, days_in_target_month = calendar.monthrange(year, month)
    day = min(value.day, days_in_target_month)
    return value.replace(year=year, month=month, day=day)


def _period_start(value: datetime, months: int) -> datetime:
    """Piso CALENDARIO (siempre anclado a Enero, nunca al mes de `value`)
    del período de `months` meses que contiene `value` -- ej. months=3:
    cualquier fecha de febrero cae en el período que arranca el 1ro de
    enero."""
    period_index = (value.month - 1) // months
    period_start_month = period_index * months + 1
    return value.replace(month=period_start_month, day=1, hour=0, minute=0, second=0, microsecond=0)


def _period_end_exclusive(period_start: datetime, months: int) -> datetime:
    """Inicio del período SIGUIENTE -- el límite superior exclusivo de
    `period_start`."""
    return _add_months(period_start, months)


def resample_periods(monthly_rows: list[dict], months: int) -> list[dict]:
    """Agrupa filas de "1M" (cada una con date/open/high/low/close/volume/
    close_time, cualquier orden) en períodos calendario de `months` meses y
    agrega: open=primero, high=máximo, low=mínimo, close=último,
    volume=suma, close_time=último -- mismo criterio que
    `app/data_downloader.py::resample_from_months`. Un período sin ninguna
    fila de 1M adentro no aparece en el resultado (no se inventa una vela
    vacía). Devuelve ordenado por `date` ascendente."""
    periods: dict[datetime, list[dict]] = {}
    for row in monthly_rows:
        period_start = _period_start(row["date"], months)
        periods.setdefault(period_start, []).append(row)

    result = []
    for period_start in sorted(periods):
        rows = sorted(periods[period_start], key=lambda r: r["date"])
        result.append({
            "date": period_start,
            "open": rows[0]["open"],
            "high": max(r["high"] for r in rows),
            "low": min(r["low"] for r in rows),
            "close": rows[-1]["close"],
            "volume": sum(r["volume"] for r in rows),
            "close_time": rows[-1]["close_time"],
        })
    return result


def get_or_build_history(
    provider: str | None, symbol: str, timeframe: str, start: datetime, end: datetime
) -> tuple[pd.DataFrame, list[datetime]]:
    """Sirve velas de una temporalidad sintética para `[start, end]` con UNA
    sola query: trae de una vez las filas YA cacheadas bajo `timeframe`
    (períodos cerrados resampleados en una llamada anterior) y las filas de
    "1M" del rango completo, alineado a período. Cualquier período sin fila
    cacheada se resamplea acá mismo; si además ya cerró (su fin ya pasó), se
    persiste vía `bulk_upsert_candles` para que la próxima consulta lo
    encuentre directo. El período EN CURSO nunca se persiste -- puede estar
    incompleto, se recalcula siempre de lo que haya en "1M" hasta el
    momento. No hace ningún fetch a un broker (asume "1M" ya cacheado,
    misma filosofía que `marketdata/services.py::get_history`) -- quien
    llama es responsable de garantizar esa cobertura antes (ver Parte 3 del
    plan: `ensure_coverage`/`ensure_full_coverage` redirigen a "1M" antes de
    llegar acá).

    `provider=None` (lectura "lo que ya esté cacheado, venga de donde
    venga" -- mismo caso que `get_history(provider=None)` para backtests con
    fuente PAPER) nunca persiste nada nuevo: sin un proveedor concreto no
    hay una partición inequívoca en la que escribir, y mezclar velas "1M" de
    proveedores distintos en un mismo período resampleado sería
    semánticamente incorrecto -- se sirve el cálculo igual, solo que no
    queda cacheado para la próxima vez.

    Devuelve `(DataFrame recortado exactamente a [start, end], timestamps de
    los períodos que tuvieron que resamplearse EN ESTA llamada)` -- lo
    segundo lo usa `CandleViewSet` para avisarle al cliente que parte de lo
    devuelto fue construido, no leído tal cual de datos cacheados."""
    months = _MONTHS_PER_PERIOD[timeframe]
    start, end = aware(start), aware(end)
    if start > end:
        return pd.DataFrame(columns=_COLUMNS), []

    aligned_start = _period_start(start, months)
    aligned_end_exclusive = _period_end_exclusive(_period_start(end, months), months)

    filters: dict = {
        "interval_code__in": [timeframe, TimeframeChoices.MONTH1],
        "time__gte": aligned_start,
        "time__lt": aligned_end_exclusive,
    }
    if provider:
        filters["provider_symbol"] = partition_key(provider, symbol)
        qs = Candle.objects.filter(**filters).order_by("time")
    else:
        filters["symbol"] = symbol
        # Group by (interval_code, time), not just time -- this reads BOTH
        # the synthetic timeframe's own cache and the underlying "1M" rows
        # together, and a period-start can coincidentally share a timestamp
        # with an unrelated "1M" row; deduping by time alone would wrongly
        # collapse those. See `dedupe_candles_by_time`'s own docstring for
        # why the symbol-only (PAPER) case needs this at all.
        qs = dedupe_candles_by_time(Candle.objects.filter(**filters), "interval_code")

    rows = list(
        qs.values("interval_code", "time", "open", "high", "low", "close", "volume", "close_time")
    )

    existing_periods: dict[datetime, dict] = {}
    monthly_rows: list[dict] = []
    for row in rows:
        candle = {
            "date": row["time"], "open": row["open"], "high": row["high"], "low": row["low"],
            "close": row["close"], "volume": row["volume"], "close_time": row["close_time"],
        }
        if row["interval_code"] == timeframe:
            existing_periods[row["time"]] = candle
        else:
            monthly_rows.append(candle)

    now = dj_timezone.now()
    constructed: list[datetime] = []
    combined: dict[datetime, dict] = dict(existing_periods)

    for candle in resample_periods(monthly_rows, months):
        period_start = candle["date"]
        if period_start in existing_periods:
            continue  # ya cacheado, no hace falta recalcular ni re-persistir
        combined[period_start] = candle
        constructed.append(period_start)
        if provider and _period_end_exclusive(period_start, months) <= now:
            bulk_upsert_candles(provider, symbol, timeframe, pd.DataFrame([candle]))

    ordered = sorted(combined.values(), key=lambda c: c["date"])
    trimmed = [c for c in ordered if start <= c["date"] <= end]
    df = pd.DataFrame(trimmed, columns=_COLUMNS) if trimmed else pd.DataFrame(columns=_COLUMNS)
    constructed_in_range = sorted(t for t in constructed if start <= t <= end)
    return df, constructed_in_range
