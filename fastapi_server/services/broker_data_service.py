from datetime import datetime

import pandas as pd
from fastapi import HTTPException

from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.market_data.provider import DataFormat
from fastapi_server.schemas.brokers import BrokerId
from fastapi_server.services.market_data_service import NoDataError


def fetch_broker_candles(
    broker_id: BrokerId,
    symbol: str,
    interval: str,
    start_date: datetime,
    end_date: datetime,
    testnet: bool,
) -> pd.DataFrame:
    broker_enum = AvailableBrokers[broker_id.value.upper()]
    broker_name = AvailableBrokers.BINANCE
    try:
        broker = BrokerFactory.get_broker(broker_name, testnet=testnet, test_order=True)
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Could not initialize broker '{broker_id.value}': {exc}"
        ) from exc

    market_data_provider = getattr(broker, "market_data_provider", None) if broker else None
    if market_data_provider is None:
        raise HTTPException(
            status_code=400, detail=f"Broker '{broker_id.value}' does not support market data."
        )

    try:
        df = market_data_provider.get_historical_candles(
            symbol, interval, start=start_date, end=end_date, format=DataFormat.OHLCV
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Error fetching candles from '{broker_id.value}': {exc}"
        ) from exc

    if df is None or df.empty:
        raise NoDataError(f"No data returned from {broker_id.value} for {symbol}/{interval}")

    return df.set_index("date")
