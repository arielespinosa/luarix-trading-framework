from __future__ import annotations

import threading
from datetime import datetime
import os
import pandas as pd

from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.paper import PaperBroker
from app.core.models.market import Candle, Fractal
from app.core.models.signals import Side
from app.tradingview.types import Trend
from data_downloader import download_data, resample_from_months
from config import settings
from contexts import EntryStatus, IPDAStrategyContext
from strategies import IPDAStrategy, TradingStrategy
from backtesting.render_graph import RenderGraph
from backtesting.stats import BacktestStats


BASE_DATA_PATH = "backtests_data"
SYMBOL = "BTCUSDT"


class LocalBacktester:
    symbol: str
    start_backtesting_date: datetime
    daily_data: pd.DataFrame
    hourly_4_data: pd.DataFrame
    broker: PaperBroker

    def __init__(self, symbol: str, start_backtesting_date: datetime, strategy: TradingStrategy, broker: PaperBroker):
        self.symbol = symbol
        self.start_backtesting_date = start_backtesting_date
        self.strategy = strategy
        self.broker = broker

        self.__setup__()
        
    def __setup__(self):
        # Ver si esto se puede quitar TODO: Ariel
        # output_dir = os.path.join(BASE_DATA_PATH, self.symbol)
        # if not os.path.exists(output_dir):
        #     os.makedirs(output_dir, exist_ok=True)
        #     download_data(self.symbol, start=settings.START, output=output_dir)
        #     df_6M = resample_from_months(monthly_file=os.path.join(output_dir, "1M.csv"), timeframe="6M")
        #     df_12M = resample_from_months(monthly_file=os.path.join(output_dir, "1M.csv"), timeframe="12M")
        #     df_6M.to_csv(os.path.join(output_dir, "6M.csv"), index=False)
        #     df_12M.to_csv(os.path.join(output_dir, "12M.csv"), index=False)

        # Cargar datos completos de las velas
        broker = self.strategy.broker
        self.hourly_4_data = broker.get_historical_data(self.symbol, "4h")
        self.daily_data = broker.get_historical_data(self.symbol, "1d")

        # Cargar datos que simulan el futuro del backtesting, es decir, los datos que se van a ir consumiendo durante el backtesting
        self.hourly_4_test_data = self.hourly_4_data[self.hourly_4_data["date"] > self.start_backtesting_date]
        self.daily_test_data = self.daily_data[self.daily_data["date"] > self.start_backtesting_date]
        
        # Inicializar el contexto de la estrategia con los datos históricos
        self.strategy.context.hourly_4_candle_df = self.hourly_4_data[self.hourly_4_data["date"] <= self.start_backtesting_date]
        self.strategy.context.daily_candle_df = self.daily_data[self.daily_data["date"] <= self.start_backtesting_date]
   
    def __update_context_with_historical_data__(self, tick_row: dict):
        # Actualizar el contexto de la estrategia con los datos históricos
        self.strategy.context.hourly_4_candle_df = pd.concat([self.strategy.context.hourly_4_candle_df, pd.DataFrame([tick_row])], ignore_index=True)
        last_daily_candle_datetime = self.strategy.context.last_daily_candle_datetime
        if last_daily_candle_datetime is None or tick_row["date"].date() > last_daily_candle_datetime.date():
            tick_row = self.daily_test_data.iloc[0] # Tomo la 1ra vela diaria del test
            self.daily_test_data = self.daily_test_data.iloc[1:].reset_index(drop=True) # Elimino del df de test la 1ra vela
            self.strategy.context.daily_candle_df = pd.concat([self.strategy.context.daily_candle_df, pd.DataFrame([tick_row])], ignore_index=True)
            self.strategy.context.last_daily_candle_datetime = tick_row["date"]

    def on_kline(self, tick_row: dict):
        # Actualizar el contexto de la estrategia con la nueva vela
        self.__update_context_with_historical_data__(tick_row)

        # Valorar la estrategia
        tick = Candle.from_dataframe_row(symbol=self.strategy.symbol, timeframe="4h", row=tick_row)
        self.strategy.broker.on_candle(tick)

        broker = self.strategy.broker
        if broker.on_kline:
            broker.on_kline(tick)
        else:
            print("Warning: Broker no tiene on_kline callback set.")
            self.strategy.on_kline(tick)

        # Sincronizar capital del contexto con el balance actual del broker
        balance = broker.get_balance()
        self.strategy.context.capital = balance.get("USDT", self.strategy.context.capital)

    def run_backtest(self, graph: RenderGraph | None = None):
        print(f"Starting backtest for {self.symbol} from {self.start_backtesting_date}")

        self.broker.start_simulation(symbol=SYMBOL, interval="4h", start=self.start_backtesting_date)

        exit()
        self.strategy.initialize_context()

        stats = BacktestStats(
            initial_capital=self.strategy.context.capital,
            symbol=self.symbol,
            start_time=self.hourly_4_test_data.iloc[0]["date"],
        )

        if graph:
            start_idx_4h = len(self.strategy.context.hourly_4_candle_df)
            graph._current_idx_4h = start_idx_4h
            if len(graph.four_hour_df) > 0:
                last_hist = graph.four_hour_df.iloc[-1]["date"]
                graph._current_idx_1d = graph._candle_idx(graph.daily_candle_df, last_hist, side="right")
            threading.Thread(target=graph.show, daemon=True).start()
            import time; time.sleep(1)

        prev_entry_status: dict = {}

        # Aquí se puede implementar la lógica de backtesting completa
        for _, row in self.hourly_4_test_data.iterrows():
            candle_time = row["date"]
            tic_row = row.to_dict()

            if graph:
                if not graph.wait_next():
                    break

            self.on_kline(tic_row)

            # Actualizar capital
            balance = self.strategy.broker.get_balance()
            capital = balance.get("USDT", self.strategy.context.capital)
            stats.update_capital(capital, candle_time)

            if graph:
                graph.advance_to(len(self.strategy.context.hourly_4_candle_df) - 1)

            # Seguimiento de entradas por estado para las STATS
            for entry in self.strategy.context.entries:
                eid = entry.client_order_id
                if eid is None:
                    continue
                old = prev_entry_status.get(eid)
                direction = "LONG" if entry.side == Side.BUY else "SHORT"

                if old is None:
                    if entry.status == EntryStatus.NEW:
                        stats.on_signal(eid, direction, candle_time)
                        if graph:
                            graph.on_entry_placed(entry)
                    elif entry.status == EntryStatus.FILLED:
                        stats.on_fill(eid, entry.price,
                                      entry.tp_price or 0, entry.sl_price or 0,
                                      candle_time, entry.quantity, direction)
                        if graph:
                            graph.on_entry_filled(entry, candle_time)
                elif old != entry.status:
                    if entry.status == EntryStatus.FILLED:
                        stats.on_fill(eid, entry.price,
                                      entry.tp_price or 0, entry.sl_price or 0,
                                      candle_time, entry.quantity, direction)
                        if graph:
                            graph.on_entry_filled(entry, candle_time)
                    elif entry.status == EntryStatus.TAKED:
                        if old == EntryStatus.NEW:
                            stats.on_fill(eid, entry.price,
                                          entry.tp_price or 0, entry.sl_price or 0,
                                          candle_time, entry.quantity, direction)
                            if graph:
                                graph.on_entry_filled(entry, candle_time)
                        stats.on_tp_hit(eid, entry.tp_price or entry.price, candle_time)
                        if graph:
                            graph.on_tp_hit(entry, candle_time)
                    elif entry.status == EntryStatus.STOP_lOSS_BROKEN:
                        if old == EntryStatus.NEW:
                            stats.on_fill(eid, entry.price,
                                          entry.tp_price or 0, entry.sl_price or 0,
                                          candle_time, entry.quantity, direction)
                            if graph:
                                graph.on_entry_filled(entry, candle_time)
                        stats.on_sl_hit(eid, entry.sl_price or entry.price, candle_time)
                        if graph:
                            graph.on_sl_hit(entry, candle_time)

                prev_entry_status[eid] = entry.status

            # Resetear contexto después de renderizar (disparado por la estrategia)
            if getattr(self.strategy.context, '_pending_reset', False):
                self.strategy.context._pending_reset = False
                self.strategy.context.cancel_pending_entries(self.strategy.broker)
                self.strategy.context.reset()

        stats.finish()

        print(stats.summary())
        print("Backtest finalizado")


if __name__ == "__main__":
    start = datetime(2024, 8, 1)

    broker = BrokerFactory.get_broker(broker_name=AvailableBrokers.PAPER, testnet=False, test_order=True)
    broker.load_csv(SYMBOL, "4h", f"{BASE_DATA_PATH}/{SYMBOL}/4h.csv")
    broker.load_csv(SYMBOL, "1d", f"{BASE_DATA_PATH}/{SYMBOL}/1d.csv")

    fractal = Fractal(high=160000, low=47000, trend=Trend.BULLISH, start_date=start)

    context = IPDAStrategyContext(symbol=SYMBOL, capital=10000, start=start, fractal=fractal)
    strategy = IPDAStrategy(symbol=SYMBOL, broker=broker, context=context)
    broker.on_execution_report = strategy.on_order_status_change
    broker.on_kline = strategy.on_kline

    backtester = LocalBacktester(symbol=SYMBOL, start_backtesting_date=start, strategy=strategy, broker=broker)
    graph = RenderGraph(context=context, start_idx_4h=len(context.hourly_4_candle_df))
    backtester.run_backtest(graph=graph)
