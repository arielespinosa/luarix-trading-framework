

from datetime import datetime
from enum import Enum
from time import sleep
from typing import List

import pandas as pd

from app.brokers.base import Broker
from app.brokers.market_data.provider import DataFormat
from app.core.models.market import Candle
from app.core.models.orders import OrderAck
from app.core.models.signals import Side
from app.strategy.base import StrategyCondition
from app.strategy.scoring import IPDAScoreCalculator
from app.strategy.types import MarketState
from app.contexts import EntryStatus, StrategyContext
from app.strategy_conditions import calc_stop_loss, calc_take_proffit, create_entries, tick_broke_fractal
from app.trade_journal import TradeJournal

class StrategyStatus(Enum):
    NOT_STARTED = "NOT_STARTED"
    RUNNING = "RUNNING"
    STOPPED = "STOPPED"

class TradingStrategy:
    symbol: str
    broker: Broker
    context: StrategyContext
    candle_df = None
    journal: TradeJournal | None = None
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

    def __init__(self, symbol:str, broker:Broker, context: StrategyContext, conditions: List[StrategyCondition]):
        self.symbol = symbol
        self.broker = broker
        self.context = context
        self.scorer = IPDAScoreCalculator(conditions)
        self.journal = TradeJournal(self.symbol)
        self.status = StrategyStatus.NOT_STARTED
        self._last_candle: Candle | None = None

    def initialize_context(self):
        self.context.initialize()
        self.status = StrategyStatus.RUNNING

    def stop_condition(self, tick: Candle) -> bool:
        # 1. Chequear si la data no ha roto los límites del fractal
        return tick_broke_fractal(tick, self.context.fractal)
    
    def _update_context_with_candle(self, tick: Candle):
        tick_dict = {
            "date": tick.open_time,
            "open": tick.open,
            "high": tick.high,
            "low": tick.low,
            "close": tick.close,
            "volume": tick.volume,
        }
        self.context.hourly_4_candle_df = pd.concat(
            [self.context.hourly_4_candle_df, pd.DataFrame([tick_dict])],
            ignore_index=True
        )
        last_daily = self.context.last_daily_candle_datetime
        if last_daily is None or tick.open_time.date() > last_daily.date():
            start = last_daily or self.context.daily_candle_df.iloc[-1]["date"]
            daily_df = self.broker.get_historical_data(self.symbol, "1d", start=start)
            daily_row = daily_df.iloc[0] if len(daily_df) > 0 else None
            if daily_row is not None:
                self.context.daily_candle_df = pd.concat(
                    [self.context.daily_candle_df, pd.DataFrame([daily_row])],
                    ignore_index=True
                )
                self.context.last_daily_candle_datetime = daily_row["date"]

    def _run_daily_analysis(self):
        from app.contexts import update_daily_structure, update_4h_orderblocks
        update_daily_structure(self.context)
        print("Analizada la estructura de 1d, guardado los indicadores")
        update_4h_orderblocks(self.context)
        print("Guardado los order blocks de 4h")

    def on_kline(self, tick: Candle):
        print(f"Received 4H candle: {tick.symbol} | {tick.open_time} | O: {tick.open} C: {tick.close} C_Time: {tick.close_time}")
        
        self._last_candle = tick
        self._update_context_with_candle(tick)

        # 1. Chequear condicion de parada (si el precio rompió el fractal)
        if self.stop_condition(tick):
            self.status = StrategyStatus.STOPPED

        # 2. Análisis diario: al comenzar un nuevo día, actualizar estructura 1d + order blocks 4h
        if tick.open_time == self.context.last_daily_candle_datetime:
            self._run_daily_analysis()

        # 3. Evaluar mercado y decidir entradas
        market = MarketState(tick=tick, df=self.context.hourly_4_candle_df, context=self.context)
        score, structure = self.scorer.calculate(market)

        # 3a. Sin entradas → crear si el score lo justifica
        if self.context.amount_of_entries == 0:
            if score >= 50 and structure.get("order_block") is not None:
                try:
                    create_entries(broker=self.broker, context=self.context,
                                  symbol=self.context.symbol, side=self.context.side,
                                  order_block=structure["order_block"],
                                  capital=self.context.capital, score=score)
                    for slot, entry in [
                        ("first_30", self.context.entry_first_30),
                        ("entry_40", self.context.entry_40),
                        ("last_30", self.context.entry_last_30)]:
                        if entry:
                            self.journal.log_entry_placed(entry, slot, tick, score, structure)
                except Exception as e:
                    print("Exception: ", e)

        # 3b. Entradas pendientes sin llenar → reemplazar si llega mejor score
        elif self.context.amount_waiting_entries > 0 and self.context.amount_filled_entries == 0:
            current_score = max((e.score for e in self.context.entries if e and e.score is not None), default=0)
            if score > current_score and score >= 50 and structure.get("order_block") is not None:
                self.context.cancel_pending_entries(self.broker)
                self.context.entry_first_30 = None
                self.context.entry_40 = None
                self.context.entry_last_30 = None
                try:
                    create_entries(broker=self.broker, context=self.context,
                                  symbol=self.context.symbol, side=self.context.side,
                                  order_block=structure["order_block"],
                                  capital=self.context.capital, score=score)
                    for slot, entry in [
                        ("first_30", self.context.entry_first_30),
                        ("entry_40", self.context.entry_40),
                        ("last_30", self.context.entry_last_30)]:
                        if entry:
                            self.journal.log_entry_placed(entry, slot, tick, score, structure)
                    print(f"  >> REPLACED entries: old_score={current_score} new_score={score}")
                except Exception as e:
                    print("Exception: ", e)

        # 3. Si tengo al menos una entrada marcada actualizo el takeprofit y el stoploss para cada una porque es dinámico
        for entry in self.context.entries:
            # Las entradas que solo tienen OCO orders para actualizar son las que se han llenado.
            # Por lo tanto, antes debe haberse llenado desde la función on_order_status_change
            
            if entry.status == EntryStatus.FILLED:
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

                # Actualizo la entrada
                entry.tp_ack = tp_ack
                entry.sl_ack = sl_ack
                entry.oco_list_id = oco_list_id
                entry.oco_tp_order_id = tp_ack.exchange_order_id
                entry.oco_sl_order_id = sl_ack.exchange_order_id
                self.journal.log_tp_sl_updated(entry, take_proffit, stop_price, tick)

    def on_order_status_change(self, msg: dict):
        """
        Callback que llama el broker cuando una entrada se ha llenado. Es decir, cuando la vela tocó el precio de entrada
        y se realizó la compra o la venta. Esta función si actualiza a FILLED la entrada.
        """
        order_status = msg.get("X")   # FILLED, PARTIALLY_FILLED, NEW, CANCELED...

        if order_status == "FILLED":
            exchange_order_id = msg.get("i")
            oco_list_id = msg.get("g")

            # Busco mi entry: primero por order ID (entrada original), luego por OCO ID (TP/SL)
            entry = self.context.get_entry(exchange_order_id)

        
            if entry is None and oco_list_id and oco_list_id != -1:
                for e in self.context.entries:
                    if str(e.oco_list_id) == str(oco_list_id):
                        entry = e
                        break

            if entry is None:
                return

            if str(oco_list_id) == str(entry.oco_list_id):
                # Si es la entrada TP o SL
                if str(msg["i"]) == str(entry.oco_tp_order_id):
                    # TP ejecutado
                    entry.status = EntryStatus.TAKED
                    entry.end = datetime.fromtimestamp(msg["T"] / 1000)
                    pnl = (float(msg.get("L", entry.price)) - entry.price) * entry.quantity
                    self.journal.log_tp_executed(entry, float(msg.get("L", entry.price)), self._last_candle)
                    print(f"  >> TP HIT price={float(msg.get('L', entry.price)):.2f} pnl=+${pnl:.2f}")
                elif str(msg["i"]) == str(entry.oco_sl_order_id):
                    # SL ejecutado
                    entry.status = EntryStatus.STOP_lOSS_BROKEN
                    entry.end = datetime.fromtimestamp(msg["T"] / 1000)
                    pnl = (float(msg.get("L", entry.price)) - entry.price) * entry.quantity
                    self.journal.log_sl_executed(entry, float(msg.get("L", entry.price)), self._last_candle)
                    print(f"  >> SL HIT price={float(msg.get('L', entry.price)):.2f} pnl=${pnl:.2f}")
                else:
                    return  # ID desconocido dentro del OCO

                # Reset cuando TP ejecutado, o cuando todas las entradas están cerradas (SL)
                all_closed = all(
                    e.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN)
                    for e in self.context.entries
                )
                if self.context.amount_taked_entries == 1 or all_closed:
                    # Señal para que el backtester limpie después de renderizar el evento
                    self.context._pending_reset = True
                    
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
                self.journal.log_entry_filled(entry, entry.price, entry.tp_price, entry.sl_price, self._last_candle)
                print(f"  >> ENTRY FILLED {entry.side.value} price={entry.price:.2f} "
                      f"qty={entry.quantity:.4f} tp={entry.tp_price:.2f} sl={entry.sl_price:.2f}")
 