from datetime import datetime
from binance import Client, ThreadedWebsocketManager
import pandas as pd
from app.core.models.market import Candle
from app.brokers.market_data.provider import DataFormat, MarketDataProvider


class BinanceMarketDataProvider(MarketDataProvider):
    def __init__(self, client: Client):
        self.client = client

    def get_last_candles(self, symbol: str, interval: str = "1m", limit: int = 100, format: DataFormat = DataFormat.OHLCV) -> list[Candle] | pd.DataFrame:
        klines = self.client.get_klines(symbol=symbol, interval=interval, limit=limit)
        if format == DataFormat.OHLCV:
            return self._klines_to_ohvl_dataframe(klines)
        elif format == DataFormat.CANDLE:
            return [self._kline_to_candle(symbol, interval, item) for item in klines]

    def get_historical_candles(
            self, 
            symbol: str, 
            interval: str, 
            start: datetime | None = None, 
            end: datetime | None = None, 
            limit: int | None = None, 
            format: DataFormat = DataFormat.OHLCV
        ) -> list[Candle] | pd.DataFrame:

        start_str = start.strftime("%Y-%m-%d %H:%M:%S") if start else None
        end_str   = end.strftime("%Y-%m-%d %H:%M:%S") if end else None

        print(f"Downloading historical candles for {symbol} from {start_str} to {end_str} with interval {interval} and limit {limit}")
        klines = self.client.get_historical_klines(symbol, interval, start_str, end_str)
        print(len(klines), klines[-1])

        if format == DataFormat.OHLCV:
            return self._klines_to_ohvl_dataframe(klines)
        elif format == DataFormat.CANDLE:
            return [self._kline_to_candle(symbol, interval, item) for item in klines]

    def get_last_price(self, symbol: str) -> float:
        ticker = self.client.get_symbol_ticker(symbol=symbol)
        return float(ticker["price"])

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        return self.client.get_order_book(symbol=symbol, limit=limit)

    def _kline_to_candle(self, symbol: str, interval: str, item: list) -> Candle:
        return Candle(
            symbol=symbol,
            timeframe=interval,
            open_time=self._ms_to_datetime(item[0]),
            open=float(item[1]),
            high=float(item[2]),
            low=float(item[3]),
            close=float(item[4]),
            volume=float(item[5]),
            close_time=self._ms_to_datetime(item[6]),
            is_closed=True,
        )
    
    def _klines_to_ohvl_dataframe(self, klines: list) -> pd.DataFrame:
        columns = ["date", "open", "high", "low", "close", "volume", "close_time"]
        data = [(
            self._ms_to_datetime(item[0]), 
            float(item[1]), 
            float(item[2]), 
            float(item[3]), 
            float(item[4]), 
            float(item[5]),
            self._ms_to_datetime(item[6])) for item in klines]
        return pd.DataFrame(data, columns=columns)
    
    def async_get_candles(self, symbol: str, interval: str = "1m", limit: int = 100):
        pass

class WebSocketBinanceMarketDataProvider():

    def __init__(self, api_key, api_secret, symbol, interval="1m", testnet=False):
        self.symbol = symbol
        self.interval = interval
        self.running = False
        self.twm = ThreadedWebsocketManager(api_key=api_key, api_secret=api_secret, testnet=testnet)

    def start(self):
        self.running = True
        self.twm.start()
        self.twm.start_kline_socket(
            callback=self._on_message,
            symbol=self.symbol,
            interval=self.interval
        )
        """  self.twm.start_user_socket(
            callback=self._on_message
        ) """

    def _on_message(self, msg):
        if not self.running:
            return
        
        event = msg.get("e")

        if event == "kline":
            self.on_kline(msg)

        elif event == "executionReport":
            self.on_execution_report(msg)

        elif event == "outboundAccountPosition":
            self.on_account_update(msg)

        elif event == "balanceUpdate":
            self.on_balance_update(msg)
            

    def on_kline(self, msg):
        """Sobrescribir o registrar un callback externo."""
        pass

    def on_execution_report(self, msg):
        pass

    def on_account_update(self, msg):
        pass

    def on_balance_update(self, msg):
        pass

    def stop(self):
        if self.running:
            self.running = False
            self.twm.stop()

    def wait(self):
        self.twm.join()

