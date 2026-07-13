from __future__ import annotations

from datetime import datetime

import pandas as pd
from app.brokers.binance import BinanceBroker
from app.brokers.market_data.provider import DataFormat

from brokers.models import BrokerAccount
from core.choices import TIMEFRAME_PANDAS_FREQ
from marketdata.models import Candle
from marketdata.partition_utils import ensure_partition_exists, partition_key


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


def _bulk_upsert_candles(provider: str, symbol: str, timeframe: str, df: pd.DataFrame) -> None:
    """Inserta/actualiza velas en Candle a partir de un DataFrame con columnas
    date/open/high/low/close/volume/close_time (mismo formato que ya usan
    PaperBroker/BinanceMarketDataProvider)."""
    ensure_partition_exists(provider, symbol)
    key = partition_key(provider, symbol)
    for _, row in df.iterrows():
        Candle.objects.update_or_create(
            provider_symbol=key, interval_code=timeframe, time=row["date"],
            defaults={
                "provider": provider,
                "symbol": symbol,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
                "close_time": row.get("close_time"),
            },
        )


def ensure_coverage(broker_account: BrokerAccount, symbol: str, timeframe: str, start: datetime, end: datetime) -> None:
    """Detecta huecos entre start/end para (provider, symbol, timeframe) en
    Candle y descarga SOLO lo que falta desde el broker real de la cuenta.

    Si broker_account.broker == PAPER no hay de dónde traer datos nuevos —
    se asume que ya están cacheados (de una corrida anterior con una cuenta
    real); no se intenta ningún fetch."""
    provider = broker_account.broker_id.lower()
    if broker_account.broker_id == "PAPER":
        return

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

    broker = BinanceBroker(api_key=broker_account.api_key, api_secret=broker_account.api_secret, testnet=broker_account.testnet)
    for gap_start, gap_end in _group_contiguous(missing, freq):
        df = broker.market_data_provider.get_historical_candles(
            symbol, interval=timeframe, start=gap_start, end=gap_end, format=DataFormat.OHLCV
        )
        if df is not None and not df.empty:
            _bulk_upsert_candles(provider, symbol, timeframe, df)


def get_history(symbol: str, timeframe: str, start: datetime, end: datetime, provider: str | None = None) -> pd.DataFrame:
    """Lee directo de Candle — llamar DESPUÉS de ensure_coverage(). `provider`
    es opcional (filtra por `symbol` solo si se omite) pero recomendado: con
    él, Postgres poda directo a la partición del símbolo en vez de escanear
    todas las particiones."""
    filters = {"interval_code": timeframe, "time__range": (start, end)}
    if provider:
        filters["provider_symbol"] = partition_key(provider, symbol)
    else:
        filters["symbol"] = symbol
    qs = Candle.objects.filter(**filters).order_by("time")
    df = pd.DataFrame(list(qs.values("time", "open", "high", "low", "close", "volume", "close_time")))
    return df.rename(columns={"time": "date"})
