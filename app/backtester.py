from __future__ import annotations

import threading
from datetime import datetime
import pandas as pd

from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.paper import PaperBroker
from app.core.models.market import Fractal
from app.core.models.signals import Side
from app.strategy.conditions import build_ipda_conditions
from app.tradingview.types import Trend
from app.contexts import EntryStatus, IPDAStrategyContext
from app.strategies import IPDAStrategy, TradingStrategy
from app.rendering.render_graph import RenderGraph
from app.rendering.stats import BacktestStats


BASE_DATA_PATH = "backtests_data"
SYMBOL = "BTCUSDT"


class StopBacktest(Exception):
    pass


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
   
    def run_backtest(self, graph: RenderGraph | None = None):
        print(f"Starting backtest for {self.symbol} from {self.start_backtesting_date}")

        self.strategy.initialize_context()

        stats = BacktestStats(
            initial_capital=self.strategy.context.capital,
            symbol=self.symbol,
            start_time=self.hourly_4_test_data.iloc[0]["date"],
        )

        prev_entry_status: dict = {}

        def _calc_total_equity(current_close: float) -> float:
            balance = self.strategy.broker.get_balance()
            cash = balance.get("USDT", self.strategy.context.capital)
            pos_value = 0.0
            for entry in self.strategy.context.entries:
                if entry.status == EntryStatus.FILLED:
                    if entry.side == Side.BUY:
                        pos_value += entry.quantity * current_close
                    else:
                        pos_value -= entry.quantity * current_close
            return cash + pos_value

        def on_candle_processed(tick_dict: dict):
            candle_time = tick_dict["date"]
            current_close = tick_dict.get("close", 0.0)

            if graph:
                graph.advance_to(len(self.strategy.context.hourly_4_candle_df) - 1)

            # Seguimiento de entradas por estado para las STATS
            for entry in self.strategy.context.entries:
                eid = entry.client_order_id
                if eid is None:
                    continue
                old = prev_entry_status.get(eid)
                direction = "LONG" if entry.side == Side.BUY else "SHORT"

                # Sin cambios
                if old == entry.status:
                    prev_entry_status[eid] = entry.status
                    continue

                # Señal nueva, sin fill/exit
                if old is None and entry.status == EntryStatus.NEW:
                    stats.on_signal(eid, direction, candle_time)
                    if graph: graph.on_entry_placed(entry)
                    prev_entry_status[eid] = entry.status
                    continue

                # ── Cambio de estado real → trackear equity ──
                total_equity = _calc_total_equity(current_close)
                self.strategy.context.capital = total_equity
                stats.update_capital(total_equity, candle_time)

                if old in (None, EntryStatus.NEW):
                    stats.on_fill(eid, entry.price, entry.tp_price or 0, entry.sl_price or 0,
                                  candle_time, entry.quantity, direction)
                    if graph: graph.on_entry_filled(entry, candle_time)

                if entry.status == EntryStatus.TAKED:
                    stats.on_tp_hit(eid, entry.tp_price or entry.price, candle_time)
                    if graph: graph.on_tp_hit(entry, candle_time)
                elif entry.status == EntryStatus.STOP_lOSS_BROKEN:
                    stats.on_sl_hit(eid, entry.sl_price or entry.price, candle_time)
                    if graph: graph.on_sl_hit(entry, candle_time)

                prev_entry_status[eid] = entry.status

            # Resetear contexto después de renderizar (disparado por la estrategia)
            if getattr(self.strategy.context, '_pending_reset', False):
                self.strategy.context._pending_reset = False
                self.strategy.context.cancel_pending_entries(self.strategy.broker)
                self.strategy.context.reset()

            if graph:
                if not graph.wait_next():
                    raise StopBacktest()

        self.broker.on_candle_processed = on_candle_processed

        if graph:
            start_idx_4h = len(self.strategy.context.hourly_4_candle_df)
            graph._current_idx_4h = start_idx_4h
            if len(graph.four_hour_df) > 0:
                last_hist = graph.four_hour_df.iloc[-1]["date"]
                graph._current_idx_1d = graph._candle_idx(graph.daily_candle_df, last_hist, side="right")
            threading.Thread(target=graph.show, daemon=True).start()
            import time; time.sleep(1)

        try:
            self.broker.start_simulation(symbol=self.symbol, interval="4h", start=self.start_backtesting_date)
        except StopBacktest:
            pass

        # Al finalizar backtest, si quedo orden abierta, cerrar inmediatamente
        if len(self.hourly_4_test_data) > 0:
            last_row = self.hourly_4_test_data.iloc[-1]
            last_close = float(last_row["close"])
            last_time = last_row["date"]
            for entry in list(self.strategy.context.entries):
                if entry.status == EntryStatus.FILLED and entry.client_order_id:
                    eid = entry.client_order_id
                    if entry.side == Side.BUY:
                        pnl = (last_close - entry.price) * entry.quantity
                    else:
                        pnl = (entry.price - last_close) * entry.quantity
                    if pnl >= 0:
                        stats.on_tp_hit(eid, last_close, last_time, pnl=pnl)
                        print(f"  >> FORCE TP at close={last_close:.2f} pnl=${pnl:.2f}")
                    else:
                        stats.on_sl_hit(eid, last_close, last_time, pnl=pnl)
                        print(f"  >> FORCE SL at close={last_close:.2f} pnl=${pnl:.2f}")
                    self.broker._balance += last_close * entry.quantity
                    entry.status = EntryStatus.TAKED if pnl >= 0 else EntryStatus.STOP_lOSS_BROKEN
                    total_equity = _calc_total_equity(last_close)
                    self.strategy.context.capital = total_equity
                    stats.update_capital(total_equity, last_time)

        last_candle = self.hourly_4_test_data.iloc[-1]["date"] if len(self.hourly_4_test_data) > 0 else None
        stats.finish(end_time=last_candle)

        print(stats.summary())
        print("Backtest finalizado")
        return stats


if __name__ == "__main__":
    start = datetime(2024, 8, 1)

    broker = BrokerFactory.get_broker(broker_name=AvailableBrokers.PAPER, testnet=False, test_order=True)
    broker.load_csv(SYMBOL, "4h", f"{BASE_DATA_PATH}/{SYMBOL}/4h.csv")
    broker.load_csv(SYMBOL, "1d", f"{BASE_DATA_PATH}/{SYMBOL}/1d.csv")

    fractal = Fractal(high=160000, low=47000, trend=Trend.BULLISH, start_date=start)

    context = IPDAStrategyContext(symbol=SYMBOL, capital=10000, start=start, fractal=fractal)
    strategy = IPDAStrategy(symbol=SYMBOL, broker=broker, context=context, conditions=build_ipda_conditions())
    broker.on_execution_report = strategy.on_order_status_change
    broker.on_kline = strategy.on_kline

    backtester = LocalBacktester(symbol=SYMBOL, start_backtesting_date=start, strategy=strategy, broker=broker)
    graph = RenderGraph(context=context, start_idx_4h=len(context.hourly_4_candle_df))
    backtester.run_backtest(graph=graph)
