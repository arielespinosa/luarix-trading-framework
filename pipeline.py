from datetime import datetime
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
capital = settings.CAPITAL
stop_loss_percent = settings.STOP_LOSS_PERCENT
stop_limit_percent = settings.STOP_LIMIT_PERCENT
start = settings.START

# Estos se setean en _setup() o desde el test
broker = None
context = None
candle_df = None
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
    current_datetime = datetime.now()

    # 1. Marcar alto y bajo anual
    high, low = get_anual_high_and_low(symbol=symbol, year=current_datetime.year, provider=broker.market_data_provider)
    context.annual_high = high
    context.annual_low = low

    # 2. Marcar alto y bajo semestral. Si el mes es el segundo semestre, se toma el alto y bajo anual
    if current_datetime.month < 6:
        high, low = get_semester_high_and_low(symbol=symbol, year=current_datetime.year, provider=broker.market_data_provider)
    context.semester_high = high
    context.semester_low = low

    # 3. Marcar fractal
    context.fractal = fractal

    # 4. Inicializar estructura de mercado
    context.daily_candle_df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval="1d", format=DataFormat.OHLCV)
    initialize_ipda_target_elements(context)


def on_4h_kline(msg):
    # Convertir los datos de entrada en una vela
    tick = Candle.from_binance(msg)

    # 1. Chequear si la data no ha roto los límites del fractal
    if tick_broke_fractal(tick, context.fractal):
        if feed is not None:
            feed.stop()
        return

    if context.amount_of_entries == 0:
        # Si no tengo ninguna entrada

        # 4. Marcar zonas/elementos prioritarios de liquidez del IPDA actualizados
        if context.last_daily_candle_datetime is None or tick.open_time > context.last_daily_candle_datetime:
            context.daily_candle_df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval="1d", format=DataFormat.OHLCV)
            initialize_ipda_target_elements(context)
        
        # Solo operamos LONG por ahora
        if context.trend != Trend.BULLISH:
            return

        # Poner if tick.is_closed == True: si se opera solamente a vela cerrada
        # 5. Obtener puntuación de indicadores
        context.side = Side.BUY
        score, structure = calc_strategy_score(tick, candle_df, context)
        if score > 50:  # TODO: change to 20 for test
            # 6. Hacer entrada — solo LONG
            try:
                create_entries(broker=broker, context=context, symbol=symbol, side=Side.BUY, order_block=structure["order_block"], capital=capital)
                log_entries_placed(context, tick.open_time)
            except Exception as e:
                print(e)
    else:
        # Si tengo al menos una entrada marcada actualizo el takeprofit y el stoploss para cada una porque es dinámico
        context.daily_candle_df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval="1d", format=DataFormat.OHLCV)

        for entry in context.entries:
            if entry.status != EntryStatus.FILLED:
                continue
            
            label = get_entry_label(context, entry)

            # Calculo el TP.
            take_proffit = calc_take_proffit(entry, context.daily_candle_df)

            # Calculo el SL.
            stop_price, stop_limit_price = calc_stop_loss(context, entry)

            # Actualizar OCO en el exchange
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
            log_pipeline_event("OCO_UPDATED", entry, label, msg=msg)


def on_order_status_change(msg: dict):
    order_status = msg.get("X")   # FILLED, PARTIALLY_FILLED, NEW, CANCELED...

    if order_status == "FILLED":
        exchange_order_id = msg.get("i")
        oco_list_id = msg.get("g")

        # Busco mi entry: primero por order ID (entrada original), luego por OCO ID (TP/SL)
        entry = context.get_entry(exchange_order_id)

        if entry is None and oco_list_id and oco_list_id != -1:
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

            # Reset cuando TP ejecutado, o cuando todas las entradas están cerradas (SL)
            all_closed = all(
                e.status in (EntryStatus.TAKED, EntryStatus.STOP_lOSS_BROKEN)
                for e in context.entries
            )
            if context.amount_taked_entries == 1 or all_closed:
                context.cancel_pending_entries(broker)
                context.reset()
                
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
            stop_price, stop_limit_price = calc_stop_loss(context, entry)

            # Calculo el TP
            if context.daily_candle_df is None:
                context.daily_candle_df = broker.market_data_provider.get_historical_candles(symbol, start=start, interval="1d", format=DataFormat.OHLCV)
            take_proffit = calc_take_proffit(entry, context.daily_candle_df)
            
            # Guardar en el entry para que el test pueda leerlo
            entry.tp_price = take_proffit
            entry.sl_price = stop_price

            # Creo los OCO en el broker — lado opuesto para cerrar la posición
            closing_side = Side.SELL if entry.side == Side.BUY else Side.BUY
            oco_list_id, tp_ack, sl_ack = broker.place_oco_order(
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
   # Marcar el fractal
   fractal = Fractal(high=60000, low=47000, trend=Trend.BULLISH, start_date=datetime(2026, 1, 1))
   main(fractal)