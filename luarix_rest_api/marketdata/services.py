from __future__ import annotations

from datetime import datetime, timezone as dt_timezone
from functools import lru_cache

import pandas as pd
from django.db.models import Count
from app.brokers.base import Broker
from app.brokers.binance import BinanceBroker
from app.brokers.bitunix import BitunixBroker
from app.brokers.market_data.provider import DataFormat
from app.brokers.market_data.live_feed import LiveMarketDataFeed, PollingMarketDataFeed, WebSocketMarketDataFeed
from django.utils import timezone as dj_timezone

from app.core.models.market import Candle as FrameworkCandle

from brokers.models import BrokerAccount
from core.choices import TIMEFRAME_PANDAS_FREQ
from marketdata.models import Candle
from marketdata.partition_utils import ensure_partition_exists, partition_key


def dedupe_candles_by_time(qs, *group_fields: str):
    """Reading `Candle` by symbol alone, with no `provider` filter (the
    PAPER-account / `get_history(provider=None)` case, see its docstring and
    `CandleViewSet.list()`) scans across every provider's partition for that
    symbol -- if 2+ real providers happen to have a cached candle at the
    EXACT same `time` (calendar-aligned 4h/1d/1M boundaries naturally
    collide, and a cross-provider backfill that copies one provider's
    candles into another's partition guarantees it), this returns more than
    one row per timestamp. Anything requiring strictly ascending, unique
    times (lightweight-charts' assertion, most consumers) breaks on that.
    `provider_symbol`-scoped reads can never hit this (a single partition's
    `(provider_symbol, interval_code, time)` is unique) -- only the
    symbol-only case needs this. Picks exactly one row per
    `(*group_fields, time)`, deterministically (`DISTINCT ON`, first by
    `provider` name) instead of an arbitrary/unstable one."""
    return qs.order_by(*group_fields, "time", "provider").distinct(*group_fields, "time")


@lru_cache(maxsize=512)
def resolve_cached_provider(symbol: str, timeframe: str) -> str | None:
    """Qué proveedor tiene REALMENTE velas cacheadas de este
    `(symbol, timeframe)`, o `None` si ninguno.

    Existe para poder convertir un `provider=None` ("lo que haya cacheado,
    venga de donde venga") en un proveedor concreto ANTES de consultar. La
    diferencia no es cosmética -- `marketdata_candle` está particionada por
    `provider_symbol`, así que filtrar por `symbol` a secas impide la poda de
    particiones:

        symbol='BTCUSDT'                   -> Parallel Append sobre 23
                                              particiones, Seq Scan en la
                                              mayoría, ~107 ms de servidor
        provider_symbol='binance_btcusdt'  -> Index Scan sobre 1 partición,
                                              ~0,03 ms de servidor

    Y, sobre todo, arregla un problema de CORRECCIÓN: si dos proveedores
    tienen la misma vela (los límites de 4h/1d son de calendario, así que
    coinciden siempre), la lectura por símbolo devuelve las dos. Medido en
    esta BD: `limit=500` sobre BTCUSDT 4h devolvía 500 filas que eran solo
    **250 velas distintas**, cada una duplicada entre `binance` y `bitunix` e
    intercalada. Todo indicador aguas abajo (Bollinger, estocástico, order
    blocks, divergencias) calculaba sobre esa serie doblada. Ver
    `docs/plans/backtest_perf_plan.md`.

    Criterio de elección: el proveedor con MÁS velas para ese par/timeframe y,
    a igualdad, el primero por orden alfabético -- determinista, para que dos
    corridas de la misma estrategia no lean de fuentes distintas.

    Cacheado en proceso: qué proveedor tiene datos de un par no cambia
    dentro de la vida útil de un worker. Tras un backfill que estrene un
    proveedor nuevo, `resolve_cached_provider.cache_clear()`."""
    row = (
        Candle.objects.filter(symbol=symbol, interval_code=timeframe)
        .values("provider_symbol")
        .annotate(n=Count("provider_symbol"))
        .order_by("-n", "provider_symbol")
        .first()
    )
    if not row:
        return None
    # `provider_symbol` es `f"{provider}_{symbol}".lower()` (ver
    # `partition_utils.partition_key`) -- se le quita el sufijo del símbolo en
    # vez de partir por "_", que rompería con cualquier proveedor que llevara
    # un guión bajo en el nombre.
    return row["provider_symbol"].removesuffix(f"_{symbol.lower()}") or None


def instantiate_broker(broker_account: BrokerAccount) -> Broker:
    """Único punto que sabe construir un `Broker` real a partir de una
    `BrokerAccount` — antes vivía inline dentro de `ensure_coverage`;
    factorizado para que `get_live_feed_for` (abajo) no tenga que repetir el
    mismo `if/elif` por proveedor. Agregar un broker nuevo a live trading es
    agregar UN `elif` acá, no uno acá y otro en cada lugar que necesite
    instanciarlo."""
    if broker_account.broker_id == "BINANCE":
        return BinanceBroker(
            api_key=broker_account.api_key, api_secret=broker_account.api_secret, testnet=broker_account.testnet
        )
    if broker_account.broker_id == "BITUNIX":
        return BitunixBroker(api_key=broker_account.api_key, api_secret=broker_account.api_secret)
    raise NotImplementedError(f"'{broker_account.broker_id}' todavía no tiene una implementación de Broker real.")


def get_live_feed_for(broker_account: BrokerAccount) -> LiveMarketDataFeed:
    """Resuelve el feed de velas en vivo para una `BrokerAccount` — push real
    por websocket cuando el broker lo soporta (hoy: Binance), y un fallback
    de polling genérico (`PollingMarketDataFeed`) sobre el `MarketDataProvider`
    REST que ese broker ya tiene para cualquier otro caso. `PaperBroker`
    nunca es la fuente de datos (ver `ensure_coverage`) — este feed siempre
    corresponde a la cuenta REAL elegida para abastecer de datos a una
    estrategia en vivo, nunca a la cuenta de ejecución paper."""
    if broker_account.broker_id == "BINANCE":
        return WebSocketMarketDataFeed(
            api_key=broker_account.api_key, api_secret=broker_account.api_secret, testnet=broker_account.testnet
        )
    broker = instantiate_broker(broker_account)
    return PollingMarketDataFeed(broker.market_data_provider)


def aware(dt: datetime) -> datetime:
    """El frontend manda rangos mezclados (`start` sin offset -- naive --,
    `end` con "Z" -- aware, ej. `normalizeEndDate()`) — `pd.date_range()`
    revienta con `TypeError: Start and end cannot both be tz-aware with
    different timezones` si uno es naive y el otro no. Normaliza ambos a UTC
    (mismo `TIME_ZONE`/`USE_TZ` del proyecto) antes de usarlos."""
    return dj_timezone.make_aware(dt, dt_timezone.utc) if dj_timezone.is_naive(dt) else dt


def _group_contiguous(missing_times: list[datetime], freq: str) -> list[tuple[datetime, datetime]]:
    """Agrupa timestamps faltantes (ya ordenados) en rangos [inicio, fin]
    contiguos según la frecuencia esperada, para pedir un solo tramo al
    broker por hueco en vez de una llamada por vela faltante."""
    if not missing_times:
        return []

    step = pd.tseries.frequencies.to_offset(freq)
    ranges: list[tuple[datetime, datetime]] = []
    range_start = missing_times[0]
    previous = missing_times[0]

    for current in missing_times[1:]:
        if previous + step != current:
            ranges.append((range_start, previous))
            range_start = current
        previous = current

    ranges.append((range_start, previous))
    return ranges


def bulk_upsert_candles(provider: str, symbol: str, timeframe: str, df: pd.DataFrame) -> None:
    """Inserta/actualiza velas en Candle a partir de un DataFrame con columnas
    date/open/high/low/close/volume/close_time (mismo formato que ya usan
    PaperBroker/BinanceMarketDataProvider).

    ⚡ Antes esto hacía `update_or_create` FILA POR FILA, o sea 2 consultas
    (SELECT + INSERT) por vela. Con la BD en Supabase (remota) eso son ~2
    viajes de red por vela: un lote de 200 velas tardaba más de un minuto, y
    era la causa real de que "Verificando velas BTCUSDT 1h" se quedara
    aparentemente colgado durante minutos en `compile_strategy`. El nombre
    decía "bulk" desde el principio; la implementación no lo era (está
    anotado como pendiente en el docstring de `marketdata/coverage.py`).

    Ahora son 2 consultas para TODO el lote:

    1. Un SELECT de los `time` que ya existen para (provider, symbol,
       timeframe) en el rango del DataFrame.
    2. Un `bulk_create` de los que faltan.

    Las que ya existen no se reescriben si sus valores coinciden -- una vela
    CERRADA es un hecho inmutable, reescribirla con los mismos números es
    tráfico gratis. Las que sí difieren (típicamente solo la última del lote,
    que pudo bajarse sin cerrar) se actualizan una a una: son pocas o ninguna,
    así que no vale la pena complicar esto por ellas.

    No se usa `bulk_create(update_conflicts=True)` a propósito: `Candle` tiene
    `CompositePrimaryKey` y es una tabla PARTICIONADA (`psql_partition`), y el
    soporte de `ON CONFLICT` en esa combinación es justo el terreno donde un
    fallo sería sutil. Dos consultas explícitas son igual de rápidas y no
    dependen de eso."""
    if df is None or df.empty:
        return

    ensure_partition_exists(provider, symbol)
    key = partition_key(provider, symbol)

    filas = {}
    for _, row in df.iterrows():
        filas[aware(row["date"])] = row

    existentes = {
        c.time: c
        for c in Candle.objects.filter(
            provider_symbol=key, interval_code=timeframe, time__in=list(filas.keys())
        )
    }

    def _valores(row):
        return {
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row["volume"]),
            "close_time": row.get("close_time"),
        }

    nuevas = []
    for time, row in filas.items():
        valores = _valores(row)
        actual = existentes.get(time)
        if actual is None:
            nuevas.append(Candle(
                provider_symbol=key, interval_code=timeframe, time=time,
                provider=provider, symbol=symbol, **valores,
            ))
            continue
        if any(getattr(actual, campo) != valor for campo, valor in valores.items()):
            for campo, valor in valores.items():
                setattr(actual, campo, valor)
            actual.save(update_fields=list(valores.keys()))

    if nuevas:
        # `ignore_conflicts` como red de seguridad: dos workers pidiendo el
        # mismo rango a la vez (un backtest y el feed en vivo, caso real)
        # pueden haber insertado la misma vela entre el SELECT y el INSERT.
        Candle.objects.bulk_create(nuevas, batch_size=1000, ignore_conflicts=True)


def ensure_coverage(broker_account: BrokerAccount, symbol: str, timeframe: str, start: datetime, end: datetime) -> None:
    """Detecta huecos entre start/end para (provider, symbol, timeframe) en
    Candle y descarga SOLO lo que falta desde el broker real de la cuenta.

    Si broker_account.broker == PAPER no hay de dónde traer datos nuevos —
    se asume que ya están cacheados (de una corrida anterior con una cuenta
    real); no se intenta ningún fetch.

    `timeframe` sintético (3M/6M/12M, ver `marketdata/synthetic_timeframes.py`)
    -- ningún broker lo ofrece, así que "asegurar cobertura" acá significa
    asegurar la "1M" subyacente en su lugar; el resample real ocurre recién
    al LEER (`get_history`), nunca acá."""
    from marketdata.synthetic_timeframes import is_synthetic_timeframe

    if is_synthetic_timeframe(timeframe):
        from core.choices import TimeframeChoices

        ensure_coverage(broker_account, symbol, TimeframeChoices.MONTH1, start, end)
        return

    provider = broker_account.broker_id.lower()
    if broker_account.broker_id == "PAPER":
        return

    start, end = aware(start), aware(end)
    freq = TIMEFRAME_PANDAS_FREQ[timeframe]
    expected = pd.date_range(start=start, end=end, freq=freq)
    existing = set(
        Candle.objects.filter(
            provider_symbol=partition_key(provider, symbol), interval_code=timeframe, time__range=(start, end)
        ).values_list("time", flat=True)
    )
    missing = sorted(t.to_pydatetime() for t in expected if t.to_pydatetime() not in existing)
    if not missing:
        return

    # NOTA: BitunixMarketDataProvider.get_historical_candles() ignora
    # start/end (solo devuelve las últimas N velas, ver app/brokers/market_data/
    # bitunix.py) -- limitación real de esa integración, no se resuelve acá.
    broker = instantiate_broker(broker_account)

    for gap_start, gap_end in _group_contiguous(missing, freq):
        df = broker.market_data_provider.get_historical_candles(
            symbol, interval=timeframe, start=gap_start, end=gap_end, format=DataFormat.OHLCV
        )
        if df is not None and not df.empty:
            bulk_upsert_candles(provider, symbol, timeframe, df)


def get_history(symbol: str, timeframe: str, start: datetime, end: datetime, provider: str | None = None) -> pd.DataFrame:
    """Lee directo de Candle — llamar DESPUÉS de ensure_coverage(). `provider`
    es opcional (filtra por `symbol` solo si se omite) pero recomendado: con
    él, Postgres poda directo a la partición del símbolo en vez de escanear
    todas las particiones.

    `timeframe` sintético (3M/6M/12M) delega TODO a
    `synthetic_timeframes.get_or_build_history` (resample de "1M" + caché de
    períodos cerrados) en vez de leer Candle directo -- así todo caller de
    esta función (resolve_df, PaperBacktestRunner, vistas de indicadores)
    hereda soporte para estas temporalidades sin cambios propios."""
    from marketdata.synthetic_timeframes import is_synthetic_timeframe

    if is_synthetic_timeframe(timeframe):
        from marketdata.synthetic_timeframes import get_or_build_history

        df, _ = get_or_build_history(provider, symbol, timeframe, start, end)
        return df

    start, end = aware(start), aware(end)
    filters = {"interval_code": timeframe, "time__range": (start, end)}
    if provider:
        filters["provider_symbol"] = partition_key(provider, symbol)
        qs = Candle.objects.filter(**filters).order_by("time")
    else:
        filters["symbol"] = symbol
        qs = dedupe_candles_by_time(Candle.objects.filter(**filters))
    df = pd.DataFrame(list(qs.values("time", "open", "high", "low", "close", "volume", "close_time")))
    return df.rename(columns={"time": "date"})


def upsert_candle(broker_account: BrokerAccount, candle: FrameworkCandle) -> None:
    """Inserta/actualiza una única vela ya cerrada recibida en vivo (feed real
    o polling — ver `app/brokers/market_data/live_feed.py` y
    `workflows/execution/live_manager.py`). Mismo upsert que `ensure_coverage`
    usa para huecos históricos, sólo que para "una vela nueva a la vez"."""
    df = pd.DataFrame([{
        "date": candle.open_time,
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
        "close_time": candle.close_time,
    }])
    bulk_upsert_candles(broker_account.broker_id.lower(), candle.symbol, candle.timeframe, df)


def get_recent_history(
    symbol: str, timeframe: str, upto: datetime, limit: int = 500, provider: str | None = None
) -> pd.DataFrame:
    """Últimas `limit` velas hasta `upto` (inclusive) — ventana de lookback
    para que los nodos indicadores tengan suficiente historia al procesar
    una vela en vivo (ver `workflows/execution/live_manager.py`).
    Equivalente a `get_history` pero acotado por cantidad en vez de un rango
    `start`/`end` explícito.

    `timeframe` sintético (3M/6M/12M) traduce "últimas `limit` velas" a un
    rango que cubra de sobra `limit` períodos hacia atrás (+1, por si el
    período en curso está incompleto) y delega en
    `synthetic_timeframes.get_or_build_history`, recortando al final a las
    últimas `limit` filas -- mismo mecanismo que `get_history`, así
    `GetCandlesExecutor`/`dispatch_on_start`/`live_manager.py` heredan
    soporte sin cambios propios."""
    upto = aware(upto)
    from marketdata.synthetic_timeframes import is_synthetic_timeframe

    if is_synthetic_timeframe(timeframe):
        from marketdata.synthetic_timeframes import _MONTHS_PER_PERIOD, get_or_build_history

        months = _MONTHS_PER_PERIOD[timeframe]
        start = pd.Timestamp(upto) - pd.DateOffset(months=months * (limit + 1))
        df, _ = get_or_build_history(provider, symbol, timeframe, start, upto)
        return df.tail(limit).reset_index(drop=True)

    filters: dict = {"interval_code": timeframe, "time__lte": upto}
    # Sin `provider` explícito se intenta resolver UNO concreto antes de
    # consultar. `get_history` (su hermana por rango) ya se protegía del caso
    # multi-proveedor con `dedupe_candles_by_time`, pero esta función NO -- y
    # es la que usan `GetCandlesExecutor`, `dispatch_on_start` y
    # `live_manager`. El resultado era que un `limit=500` sobre un par que dos
    # proveedores tienen cacheado devolvía 500 filas = 250 velas duplicadas,
    # intercaladas, alimentando así a todos los indicadores. Ver
    # `resolve_cached_provider`, que además habilita la poda de particiones.
    #
    # `DISTINCT ON` no sirve acá como sí sirve en `get_history`: exige ordenar
    # por la columna distinta primero (ascendente), y esta función necesita
    # las ÚLTIMAS `limit` filas -- habría que materializar la serie entera
    # para recortar el final. Resolver el proveedor evita el problema de raíz:
    # dentro de una sola partición, `(provider_symbol, interval_code, time)`
    # es la PK, así que no puede haber duplicados por construcción.
    effective_provider = provider or resolve_cached_provider(symbol, timeframe)
    if effective_provider:
        filters["provider_symbol"] = partition_key(effective_provider, symbol)
    else:
        # Ningún proveedor tiene velas de este par/timeframe: se conserva el
        # camino de siempre (que devolverá vacío) en vez de inventar nada.
        filters["symbol"] = symbol
    rows = list(
        Candle.objects.filter(**filters)
        .order_by("-time")[:limit]
        .values("time", "open", "high", "low", "close", "volume", "close_time")
    )
    rows.reverse()
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.rename(columns={"time": "date"})
