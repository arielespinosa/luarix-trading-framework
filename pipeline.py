from datetime import datetime
import pandas as pd
from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.market_data.binance import WebSocketBinanceMarketDataProvider
from app.brokers.market_data.provider import DataFormat
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Trend
from config import settings
from market_data import get_anual_high_and_low, get_historical_ohlcv, get_semester_high_and_low
from models import EntryStatus, StrategyContext
from strategy import calc_stop_loss, calc_strategy_score, calc_take_proffit, create_entries, initialize_ipda_target_elements, tick_broke_fractal
from pipeline_logger import get_entry_label, log_entries_placed, log_entry_filled, log_pipeline_event


symbol = settings.PIPELINE_SYMBOL
interval = settings.PIPELINE_INTERVAL
quantity = 10000
stop_loss_percent = 0.10
stop_limit_percent = 0.12
start = datetime(2000, 1, 1)

# Estos se setean en _setup() o desde el test
broker = None
context = None
candle_df = None
daily_candle_df = None
feed = None


def _setup():
    global broker, context, candle_df, feed

    if settings.PIPELINE_BROKER == "binance":
        api_key = settings.TEST_BINANCE_API_KEY if settings.PIPELINE_TESTNET else settings.BINANCE_API_KEY
        api_secret = settings.TEST_BINANCE_API_SECRET if settings.PIPELINE_TESTNET else settings.BINANCE_API_SECRET
        feed = WebSocketBinanceMarketDataProvider(api_key, api_secret, symbol, interval)

    broker = BrokerFactory.get_broker(
        broker_name=AvailableBrokers.BINANCE if settings.PIPELINE_BROKER == "binance" else AvailableBrokers.BITUNIX,
        testnet=settings.PIPELINE_TESTNET, test_order=True,
    )
    context = StrategyContext(start=start)
    candle_df = get_historical_ohlcv(broker.market_data_provider, symbol, interval, limit=500)


def strategy(fractal: Fractal):
    global daily_candle_df

    # 1. Marcar alto y bajo anual
    year = datetime.now().year
    high, low = get_anual_high_and_low(symbol=symbol, year=year, provider=broker.market_data_provider)
    context.annual_high = high
    context.annual_low = low

    # 2. Marcar alto y bajo semestre en curso
    high, low = get_semester_high_and_low(symbol=symbol, year=year, provider=broker.market_data_provider)
    context.semester_high = high
    context.semester_low = low

    # 3. Marcar fractal
    context.fractal = fractal

    # 4. Inicializar estructura de mercado
    daily_candle_df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval="1d", format=DataFormat.OHLCV)
    initialize_ipda_target_elements(daily_candle_df, context)


def on_4h_kline(msg):
    global daily_candle_df, candle_df

    # Convertir los datos de entrada en una vela
    tick = Candle.from_binance(msg)

    # Acumular la nueva vela al DataFrame histórico
    new_row = pd.DataFrame([{
        'open': tick.open, 'high': tick.high, 'low': tick.low,
        'close': tick.close, 'volume': tick.volume
    }])
    candle_df = pd.concat([candle_df, new_row], ignore_index=True)

    # 1. Chequear si la data no ha roto los límites del fractal
    # DUDA: Esta vela que se chequea debería ser la del mes pq es la temporalidad en la que se analiza el fractal
    # DUDA: Debería comprobarse que rompe solo cuando cierra la vela o en cualquier momento?
    if tick_broke_fractal(tick, context.fractal):
        if feed is not None:
            feed.stop()
        return

    if context.amount_of_entries == 0:
        # Si no tengo ninguna entrada

        # 4. Marcar zonas/elementos prioritarios de liquidez del IPDA actualizados
        if tick.open_time > context.last_daily_candle_datetime:
            daily_candle_df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval="1d", format=DataFormat.OHLCV)
            initialize_ipda_target_elements(daily_candle_df, context)
        
        # Poner if tick.is_closed == True: si se opera solamente a vela cerrada
        # 5. Obtener puntuación de indicadores
        score = calc_strategy_score(tick, candle_df, context)
        if score > 20:  # TODO: change to 50 (20 for test)
            # 6. Hacer entrada
            side = Side.BUY if context.trend == Trend.BULLISH else Side.SELL
            create_entries(broker=broker, context=context, symbol=symbol, side=side, price=tick.low, quantity=quantity)
            log_entries_placed(context, tick.open_time)
    else:
        # Si tengo al menos una entrada marcada actualizo el takeprofit y el stoploss para cada una porque es dinámico
        for entry in context.entries:
            if entry.status != EntryStatus.FILLED:
                continue
            label = get_entry_label(context, entry)

            # Calculo el TP.
            take_proffit = calc_take_proffit(candle_df) # Esto implica que las entradas siempre tendrán el mismo TP
            
            # Calculo el SL. Esto debe ser dinámico (stop_loss = calc_stop_loss(context)), por ahora es un % por debajo del precio 
            stop_price = entry.price - (entry.price * stop_loss_percent)
            stop_limit_price = entry.price - (entry.price * stop_limit_percent)

            # Actualizar OCO en el exchange
            # Creo los OCO nuevos en el broker
            oco_list_id, tp_ack, sl_ack = broker.update_oco(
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
            log_entry_filled(entry, label, msg)


def on_order_status_change(msg):
    order_status = msg.get("X")   # FILLED, PARTIALLY_FILLED, NEW, CANCELED...

    if order_status == "FILLED":
        client_order_id = msg.get("c")
        exchange_order_id = msg.get("i")
        oco_list_id = msg.get("g")

        # Busco mi entry en el context
        entry = context.get_entry(client_order_id, exchange_order_id)
        
        # Si no se encontró por IDs directos, buscar por OCO list ID (para TP/SL)
        if entry is None and oco_list_id:
            for e in context.entries:
                if e.oco_list_id == oco_list_id:
                    entry = e
                    break

        if entry is None:
            return
        
        label = get_entry_label(context, entry)

        if oco_list_id == entry.oco_list_id:
            # Si es la entrada TP o SL
            if msg["i"] == entry.oco_tp_order_id:
                # TP ejecutado
                # TODO: Chequear el cambio este de estado, me da error
                # entry.tp_ack.status = OrderStatus.TAKE_PROFIT_ACTIVATED
                entry.status = EntryStatus.TAKED
                entry.end = datetime.now()
                log_pipeline_event("TP_EXECUTED", entry, label, msg=msg)

            elif msg["i"] == entry.oco_sl_order_id:
                # SL ejecutado
                # TODO: Chequear el cambio este de estado, me da error
                # entry.sl_ack.status = OrderStatus.STOP_LOSE_ACTIVATED
                entry.status = EntryStatus.STOP_lOSS_BROKEN
                entry.end = datetime.now()
                log_pipeline_event("SL_EXECUTED", entry, label, msg=msg)
            else:
                return  # ID desconocido dentro del OCO

            # Compruebo que hayan 2 ordenes más activas o paro y reinicio el context
            if context.active_entries == 1:
                context.cancel_entries(broker)
                context.reset()            
                
        else:
            # Es la entrada original que el precio tocó y se realizó la compra
            # Si una de las entradas puestas se activa, seteo el SL y el TP
            tp_ack: OrderAck
            sl_ack: OrderAck

            # Calculo el SL. Esto debe ser dinámico (stop_loss = calc_stop_loss(context)), por ahora es un % por debajo del precio 
            stop_price = entry.price - (entry.price * stop_loss_percent)
            stop_limit_price = entry.price - (entry.price * stop_limit_percent) 

            # Calculo el TP 
            take_proffit = calc_take_proffit(candle_df)
            
            # Guardar en el entry para que el test pueda leerlo
            entry.tp_price = take_proffit
            entry.sl_price = stop_price

            # Creo los OCO en el broker
            oco_list_id, tp_ack, sl_ack = broker.place_oco_order(
                symbol=entry.symbol, 
                side=entry.side, 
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
            log_entry_filled(entry, label, msg)

        
def main(fractal: Fractal):
    _setup()
    strategy(fractal)
    if feed is not None:
        feed.on_kline = on_4h_kline
        feed.on_execution_report = on_order_status_change
        feed.start()
        feed.wait()


if __name__ == "__main__":
   fractal = Fractal(high=60000, low=47000, trend=Trend.BULLISH, start_date=datetime(2026, 4, 1))
   main(fractal)