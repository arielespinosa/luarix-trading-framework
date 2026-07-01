

from datetime import datetime
from enum import Enum
from time import timezone

import pandas as pd

from app.brokers.base import Broker
from app.brokers.factory import BrokerFactory
from app.brokers.market_data.provider import DataFormat
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck
from app.core.models.signals import Side
from market_data import get_anual_high_and_low, get_semester_high_and_low
from models import EntryStatus, StrategyContext
from strategy import calc_stop_loss, calc_strategy_score, calc_take_proffit, create_entries, initialize_ipda_target_elements, tick_broke_fractal
from trade_journal import TradeJournal

class StrategyStatus(Enum):
    NOT_STARTED = "NOT_STARTED"
    RUNNING = "RUNNING"
    STOPPED = "STOPPED"

class TradingStrategy:
    symbol: str
    broker: Broker
    context: StrategyContext
    candle_df = None
    journal = TradeJournal(symbol)
    status = StrategyStatus.NOT_STARTED

    def initialize_context(self):
        raise NotImplementedError("Subclasses must implement the initialize_context method.")
    
    def strategy(self):
        raise NotImplementedError("Subclasses must implement the strategy method.")

    def stop_condition(self, tick: Candle) -> bool:
        raise NotImplementedError("Subclasses must implement the stop_condition method.")
    
    def strategy(self):
        raise NotImplementedError("Subclasses must implement the strategy method.")
    
    def on_kline(self, tick: Candle):
        raise NotImplementedError("Subclasses must implement the on_kline method.")
    
    def on_order_status_change(self, msg: dict):
        raise NotImplementedError("Subclasses must implement the on_order_status_change method.")
    
    def start(self):
        raise NotImplementedError("Subclasses must implement the start method.")


class IPDAStrategy(TradingStrategy):

    def __init__(self, symbol, broker, context: StrategyContext):
        self.symbol = symbol
        self.broker = broker
        self.context = context
        self.journal = TradeJournal(symbol)
        self.status = StrategyStatus.NOT_STARTED

    def initialize_context(self):
        fractal_start_date = self.context.fractal.start_date

        # 1. Marcar alto y bajo anual
        high, low = get_anual_high_and_low(symbol=self.context.symbol, year=fractal_start_date.year, provider=self.broker.market_data_provider)
        self.context.annual_high = high
        self.context.annual_low = low

        # 2. Marcar alto y bajo semestral. Si el mes es el segundo semestre, se toma el alto y bajo anual
        if fractal_start_date.month < 6:
            high, low = get_semester_high_and_low(symbol=self.context.symbol, year=fractal_start_date.year, provider=self.broker.market_data_provider)
        self.context.semester_high = high
        self.context.semester_low = low

        # 4. Inicializar estructura de mercado
        self.context.daily_candle_df = self.broker.market_data_provider.get_historical_candles(self.context.symbol, start=START, interval="1d", format=DataFormat.OHLCV)
        self.context.hourly_4_candle_df = self.broker.market_data_provider.get_historical_candles(self.context.symbol, start=self.context.fractal.start_date, interval="4h", format=DataFormat.OHLCV)
        initialize_ipda_target_elements(self.context)

    def stop_condition(self, tick: Candle) -> bool:
        # 1. Chequear si la data no ha roto los límites del fractal
        if tick_broke_fractal(tick, self.context.fractal):
            self.status = StrategyStatus.STOPPED
            return True
        return False
    
    def on_kline(self, tick: Candle):
        print(f"Received 4H candle: {tick.symbol} | {tick.open_time} | O: {tick.open} H: {tick.high} L: {tick.low} C: {tick.close} V: {tick.volume}")

        # 1. Chequear condicion de parada de la estrategia (si el precio rompió el fractal)
        if self.stop_condition(tick):
            return

        # Agregar la vela al DataFrame de velas 4H
        if isinstance(self.context.hourly_4_candle_df, pd.DataFrame) and not self.context.hourly_4_candle_df.empty:
            self.context.hourly_4_candle_df = pd.concat([self.context.hourly_4_candle_df, pd.DataFrame([{
                'date': tick.open_time,
                'open': tick.open,
                'high': tick.high,
                'low': tick.low,
                'close': tick.close,
                'volume': tick.volume,
                'close_time': tick.close_time
            }])], ignore_index=True)   

        if self.context.amount_of_entries == 0:
            # Si no tengo ninguna entrada

            # 4. si la vela es del nuevo día, marcar zonas/elementos prioritarios de liquidez del IPDA actualizados
            if self.context.last_daily_candle_datetime is None or tick.open_time > self.context.last_daily_candle_datetime:
                self.context.daily_candle_df = self.broker.market_data_provider.get_historical_candles(self.context.symbol, start=START, interval="1d", format=DataFormat.OHLCV)
                initialize_ipda_target_elements(self.context)
            
            score, structure = calc_strategy_score(tick, self.context.hourly_4_candle_df, self.context)       
            
            if score >= 50 and structure.get("order_block") is not None:
                # 6. Hacer entrada
                try:
                    create_entries(broker=self.broker, context=self.context, symbol=self.context.symbol, side=self.context.side, order_block=structure["order_block"], capital=self.context.capital)
                    for slot, entry in [("first_30", self.context.entry_first_30), ("entry_40", self.context.entry_40), ("last_30", self.context.entry_last_30)]:
                        if entry:
                            self.journal.log_entry_placed(entry, slot, tick, score, structure, self.context)
                except Exception as e:
                    print(e)
        else:
            # Si tengo al menos una entrada marcada actualizo el takeprofit y el stoploss para cada una porque es dinámico
            self.context.daily_candle_df = self.broker.market_data_provider.get_historical_candles(self.context.symbol, start=START, interval="1d", format=DataFormat.OHLCV)

            for entry in self.context.entries:
                if entry.status != EntryStatus.FILLED:
                    continue
                
                # Calculo el TP.
                take_proffit = calc_take_proffit(entry, self.context.daily_candle_df)

                # Calculo el SL.
                stop_price, stop_limit_price = calc_stop_loss(self.context, entry)

                # Actualizar OCO en el exchange
                oco_list_id, tp_ack, sl_ack = self.broker.update_oco(
                    entry=entry,
                    new_tp=take_proffit,
                    new_sl=stop_price,
                    new_sl_limit=stop_limit_price
                )

                # Actualizo la entrada en mi contexto
                entry.tp_ack = tp_ack
                entry.sl_ack = sl_ack
                entry.oco_list_id = oco_list_id
                entry.oco_tp_order_id = tp_ack.exchange_order_id
                entry.oco_sl_order_id = sl_ack.exchange_order_id
                entry.status = EntryStatus.FILLED
                self.journal.log_tp_sl_updated(entry, take_proffit, stop_price, tick)

    def on_order_status_change(self, msg: dict):
        order_status = msg.get("X")   # FILLED, PARTIALLY_FILLED, NEW, CANCELED...

        if order_status == "FILLED":
            exchange_order_id = msg.get("i")
            oco_list_id = msg.get("g")

            # Busco mi entry: primero por order ID (entrada original), luego por OCO ID (TP/SL)
            entry = self.context.get_entry(exchange_order_id)

            if entry is None and oco_list_id and oco_list_id != -1:
                for e in self.context.entries:
                    if e.oco_list_id == oco_list_id:
                        entry = e
                        break

            if entry is None:
                return
            
            if oco_list_id == entry.oco_list_id:
                # Si es la entrada TP o SL
                if msg["i"] == entry.oco_tp_order_id:
                    # TP ejecutado
                    # TODO: Chequear el cambio este de estado, me da error
                    # entry.tp_ack.status = OrderStatus.TAKE_PROFIT_ACTIVATED
                    entry.status = EntryStatus.TAKED
                    entry.end = datetime.now()
                    self.journal.log_tp_executed(entry, float(msg.get("L", entry.price)), datetime.now(timezone.utc))

                elif msg["i"] == entry.oco_sl_order_id:
                    # SL ejecutado
                    # TODO: Chequear el cambio este de estado, me da error
                    # entry.sl_ack.status = OrderStatus.STOP_LOSE_ACTIVATED
                    entry.status = EntryStatus.STOP_lOSS_BROKEN
                    entry.end = datetime.now()
                    self.journal.log_sl_executed(entry, float(msg.get("L", entry.price)), datetime.now(timezone.utc))
                else:
                    return  # ID desconocido dentro del OCO

                # Reset cuando TP ejecutado, o cuando todas las entradas están cerradas (SL)
                all_closed = all(
                    e.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN)
                    for e in self.context.entries
                )
                if self.context.amount_taked_entries == 1 or all_closed:
                    self.context.cancel_pending_entries(self.broker)
                    self.context.reset()
                    
            else:
                # Es la entrada original que el precio tocó y se realizó la compra. Seteo el SL y el TP
                tp_ack: OrderAck
                sl_ack: OrderAck

                # Usar precio de llenado real (no el límite de la orden) para TP/SL
                if msg.get("Z") and msg.get("z"):
                    try:
                        fill_qty = float(msg["z"])
                        if fill_qty > 0:
                            entry.price = float(msg["Z"]) / fill_qty
                    except (ValueError, ZeroDivisionError):
                        pass

                # Calculo el SL.
                stop_price, stop_limit_price = calc_stop_loss(self.context, entry)

                # Calculo el TP
                if self.context.daily_candle_df is None:
                    self.context.daily_candle_df = self.broker.market_data_provider.get_historical_candles(self.context.symbol, start=start, interval="1d", format=DataFormat.OHLCV)
                take_proffit = calc_take_proffit(entry, self.context.daily_candle_df)
                
                # Guardar en el entry para que el test pueda leerlo
                entry.tp_price = take_proffit
                entry.sl_price = stop_price

                # Creo los OCO en el broker — lado opuesto para cerrar la posición
                closing_side = Side.SELL if entry.side == Side.BUY else Side.BUY
                oco_list_id, tp_ack, sl_ack = self.broker.place_oco_order(
                    symbol=entry.symbol,
                    side=closing_side,
                    quantity=entry.quantity,
                    take_profit_price=take_proffit,
                    stop_price=stop_price,
                    stop_limit_price=stop_limit_price
                )

                # Actualizo la entrada en mi contexto
                entry.tp_ack = tp_ack
                entry.sl_ack = sl_ack
                entry.oco_list_id = oco_list_id
                entry.oco_tp_order_id = tp_ack.exchange_order_id
                entry.oco_sl_order_id = sl_ack.exchange_order_id
                entry.status = EntryStatus.FILLED
                self.journal.log_entry_filled(entry, entry.price, entry.tp_price, entry.sl_price, datetime.now(timezone.utc))
 
    def start(self):
        self.setup()
        self.strategy()

        self.on_4h_kline()





        """ if self.feed is not None:
            self.feed.on_kline = self.on_4h_kline
            self.feed.on_execution_report = self.on_order_status_change
            print("Starting WebSocket feed...")
            self.feed.start()
            self.feed.wait() """
   