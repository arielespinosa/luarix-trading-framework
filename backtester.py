from datetime import datetime
import os

import pandas as pd

from app.brokers.factory import BrokerFactory
from app.brokers.market_data.provider import DataFormat
from app.core.models.market import Candle, Fractal
from app.tradingview.types import Trend
from data_downloader import download_data, resample_from_months
from config import settings
from models import IPDAStrategyContext, StrategyContext
from pipeline import StrategyPipeline
from strategies import IPDAStrategy, TradingStrategy


BASE_DATA_PATH = "backtests_data"

SYMBOL = "BTCUSDT"

class LocalBacktester:
    symbol: str
    start_backtesting_date: datetime

    daily_data: pd.DataFrame
    hourly_4_data: pd.DataFrame

    def __init__(self, symbol: str, start_backtesting_date: datetime, strategy: TradingStrategy):
        self.symbol = symbol
        self.start_backtesting_date = start_backtesting_date
        self.strategy = strategy

        self.__setup__()
        
    def __setup__(self):
        # Descargar los datos históricos de Binance si no existen localmente
        output_dir = os.path.join(BASE_DATA_PATH, self.symbol)
        if not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)
            download_data(self.symbol, start=settings.START, output=output_dir)
            df_6M = resample_from_months(monthly_file=os.path.join(output_dir, "1M.csv"), timeframe="6M")
            df_12M = resample_from_months(monthly_file=os.path.join(output_dir, "1M.csv"), timeframe="12M")
            df_6M.to_csv(os.path.join(output_dir, "6M.csv"), index=False)
            df_12M.to_csv(os.path.join(output_dir, "12M.csv"), index=False)
        
        # Cargar datos completos de las velas
        self.daily_data = self.__load_daily_data__()
        self.hourly_4_data = self.__load_hourly_4_data__()

        # Cargar datos que simulan el futuro del backtesting, es decir, los datos que se van a ir consumiendo durante el backtesting
        self.daily_test_data = self.daily_data[self.daily_data["date"] >= self.start_backtesting_date]
        self.hourly_4_test_data = self.hourly_4_data[self.hourly_4_data["date"] >= self.start_backtesting_date]

        # Inicializar el contexto de la estrategia con los datos históricos
        self.strategy.context.hourly_4_candle_df = self.hourly_4_data
        self.strategy.context.daily_candle_df = self.daily_data
   
    def __load_data__(self, fpath):
        df = pd.read_csv(fpath)
        lwc_df = df.copy()

        if 'Unnamed: 0' in lwc_df.columns:
            lwc_df = lwc_df.drop(columns='Unnamed: 0')

        if 'volume' in lwc_df.columns:
            lwc_df = lwc_df.drop(columns='volume')

        lwc_df["date"] = (pd.to_datetime(lwc_df["date"], utc=True).dt.tz_localize(None))
        return lwc_df
    
    def __load_daily_data__(self):
        fpath = f"{BASE_DATA_PATH}/{self.symbol}/1d.csv"
        return self.__load_data__(fpath)

    def __load_hourly_4_data__(self):
        fpath = f"{BASE_DATA_PATH}/{self.symbol}/4h.csv"
        return self.__load_data__(fpath)

    def on_kline(self, candle):
        tick = Candle.from_dataframe_row(symbol=self.strategy.symbol, timeframe="4h", row=candle)
        self.strategy.on_kline(tick)

    def run_backtest(self):
        self.strategy.initialize_context()

        print(f"Starting backtest for {self.symbol} from {self.start_backtesting_date}")

        # Aquí se puede implementar la lógica de backtesting completa
        """ for index, row in self.hourly_4_test_data.iterrows():
            candle = row.to_dict()
            self.on_kline(candle) """


if __name__ == "__main__":
    start = datetime(2026, 1, 1)
    broker = BrokerFactory.get_broker(broker_name="binance", testnet=False, test_order=True)

    fractal = Fractal(high=60000, low=47000, trend=Trend.BULLISH, start_date=start)
    
    context = IPDAStrategyContext(symbol=SYMBOL, capital=10000, start=start)
    context.fractal = fractal
    
    strategy = IPDAStrategy(symbol=SYMBOL, broker=broker, context=context)
    backtester = LocalBacktester(symbol="BTCUSDT", start_backtesting_date=start, strategy=strategy)
    backtester.run_backtest()
