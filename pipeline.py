from datetime import datetime
import time
from binance import ThreadedWebsocketManager
import pandas as pd
from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.market_data.binance import WebSocketBinanceMarketDataProvider
from app.core.models.market import Candle
from app.core.models.signals import Side
from app.tradingview.types import Trend
from config import settings
from market_data import get_anual_high_and_low, get_historical_ohlcv, get_semester_high_and_low
from models import StrategyContext
from strategy import calc_strategy_score, create_entries, initialize_ipda_target_elements, tick_broke_fractal


api_key = settings.TEST_BINANCE_API_KEY
api_secret = settings.TEST_BINANCE_API_SECRET
symbol = 'BTCUSDT'
interval="1m"

broker = BrokerFactory.get_broker(broker_name=AvailableBrokers.BINANCE, testnet=True, test_order=True)
feed = WebSocketBinanceMarketDataProvider(api_key, api_secret, symbol, interval)
context = StrategyContext(start=datetime(2010, 1, 1))

candle_df = get_historical_ohlcv(broker.market_data_provider, symbol, interval, limit=500)


def luis_strategy():

    # 1. Marcar alto y bajo anual
    year = datetime.now().year
    high, low = get_anual_high_and_low(symbol=symbol, year=year)
    context.annual_high = high
    context.annual_low = low

    # 2. Marcar alto y bajo semestre en curso
    high, low = get_semester_high_and_low(symbol=symbol, year=year)
    context.semester_high = high
    context.semester_low = low

    # 3. Marcar tendencia
    context.trend = Trend.BULLISH   


def luis_strategy_4h_operative(msg):
    global candle_df

    # Convertir los datos de entrada en una vela
    tick = Candle.from_binance(msg)

    # Acumular la nueva vela al DataFrame histórico
    new_row = pd.DataFrame([{
        'open': tick.open, 'high': tick.high, 'low': tick.low,
        'close': tick.close, 'volume': tick.volume
    }])
    candle_df = pd.concat([candle_df, new_row], ignore_index=True)

    # 1. Chequear si la data no ha roto los límites del fractal
    if tick_broke_fractal(tick):
        feed.stop()

    if context.ammount_of_entries == 0:
        # Si no tengo ninguna entrada
        # 4. Marcar zonas/elementos prioritarios de liquidez del IPDA
        initialize_ipda_target_elements(candle_df, context)
        
        # 5. Obtener puntuación de indicadores
        score = calc_strategy_score(tick, candle_df, context)
        if score > 50:
            # 6. Hacer entrada
            side = Side.SELL # Esto hay que cambiarlo
            quantity = 10000
            create_entries(broker=broker, context=context, symbol=symbol, side=side, quantity=quantity)
    else:
        """
        Si tengo al menos una entrada marcada no hago nada.
        El otro callback (luis_strategy_detect_order_status_change) se encarga de monitorizarlas y concluir el proceso
        """
        pass


def luis_strategy_detect_order_status_change(msg):
    order_status = msg.get("X")   # FILLED, PARTIALLY_FILLED, NEW, CANCELED...
    
    if order_status == "FILLED":
        # Si una de las entradas puestas se activa para compra o venta, seteo el SL y el TP
        
        tp_ack, sl_ack = broker.place_oco_order()

        
def main():
    feed.on_kline = luis_strategy_4h_operative
    feed.on_execution_report = luis_strategy_detect_order_status_change
    feed.start()
    feed.wait()


if __name__ == "__main__":
   main()