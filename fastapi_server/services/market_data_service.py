from datetime import datetime

import pandas as pd
from binance.exceptions import BinanceAPIException
from fastapi import HTTPException

from app.brokers.market_data.binance import BinanceMarketDataProvider
from app.brokers.market_data.provider import DataFormat
from fastapi_server.catalog.intervals import INTERVAL_IDS
from fastapi_server.catalog.providers import PROVIDER_IDS


class NoDataError(Exception):
    """No se encontraron velas para el symbol/interval/rango de fechas pedido."""


def fetch_ohlcv(
    provider_instance: BinanceMarketDataProvider,
    symbol: str,
    provider: str,
    interval: str,
    start_date: datetime,
    end_date: datetime,
) -> pd.DataFrame:
    if provider not in PROVIDER_IDS:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    if interval not in INTERVAL_IDS:
        raise HTTPException(status_code=404, detail=f"Unknown interval: {interval}")

    try:
        df = provider_instance.get_historical_candles(
            symbol,
            interval,
            start=start_date,
            end=end_date,
            format=DataFormat.OHLCV,
        )
    except BinanceAPIException as exc:
        raise NoDataError(f"No data returned from Binance for {symbol}/{interval}: {exc}") from exc

    if df is None or df.empty:
        raise NoDataError(f"No data returned from Binance for {symbol}/{interval}")

    return df.set_index("date")
