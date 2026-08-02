from datetime import datetime
import os

import pandas as pd
from app.brokers.credentials import BrokerCredentials
from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.market_data.provider import DataFormat
from config import settings


def download_data(symbol: str, start: datetime, output:str, broker_name=AvailableBrokers.BINANCE, intervals=["1d", "4h", "1M"]):
    credentials = BrokerCredentials(
        api_key=settings.BINANCE_API_KEY, api_secret=settings.BINANCE_API_SECRET,
        test_api_key=settings.TEST_BINANCE_API_KEY, test_api_secret=settings.TEST_BINANCE_API_SECRET,
    )
    broker = BrokerFactory.get_broker(
        broker_name=broker_name, testnet=False, test_order=True,
        credentials=credentials, trading_mode=settings.TRADING_MODE, allow_live_trading=settings.ALLOW_LIVE_TRADING,
    )
    os.makedirs(output, exist_ok=True)
    for interval in intervals:
        df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval=interval, format=DataFormat.OHLCV)
        output_dir = os.path.join(output, f"{interval}.csv")
        df.to_csv(output_dir, index=False)


def resample_from_months(monthly_file: str, timeframe: str) -> pd.DataFrame:
    """
    Resamplea un fichero de velas mensuales a un timeframe superior.

    Parámetros
    ----------
    monthly_file : str
        Ruta al CSV con velas mensuales (1M).
    timeframe : str
        "6M" -> Semestral
        "12M" -> Anual

    Devuelve
    --------
    pd.DataFrame
    """

    if not os.path.exists(monthly_file):
        raise FileNotFoundError(f"Monthly file not found: {monthly_file}")

    df = pd.read_csv(monthly_file)

    df["date"] = pd.to_datetime(df["date"])
    if "close_time" in df.columns:
        df["close_time"] = pd.to_datetime(df["close_time"])

    # Calcular el inicio del periodo
    if timeframe == "6M":
        df["_period"] = [
            pd.Timestamp(year=d.year, month=1 if d.month <= 6 else 7, day=1)
            for d in df["date"]
        ]

    elif timeframe == "12M":
        df["_period"] = [
            pd.Timestamp(year=d.year, month=1, day=1)
            for d in df["date"]
        ]

    else:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    agg = {
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }

    if "close_time" in df.columns:
        agg["close_time"] = "last"

    result = (
        df.groupby("_period", as_index=False)
          .agg(agg)
          .rename(columns={"_period": "date"})
    )

    return result


def data_interval_creator(output:str, invervals=["6M", "12M"]):
    for interval in invervals:
        df_interval = resample_from_months(os.path.join(output, "1M.csv"), interval)
        output_dir = os.path.join(output, f"{interval}.csv")
        df_interval.to_csv(output_dir, index=False)


if __name__ == "__main__":
    download_data("BTCUSDT", start=settings.START, output="backtests_data\\BTCUSDT")