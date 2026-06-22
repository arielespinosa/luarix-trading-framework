from datetime import datetime
import time
from binance import ThreadedWebsocketManager
import pandas as pd
from app.brokers.market_data.binance import WebSocketBinanceMarketDataProvider
from app.core.models.market import Candle
from app.tradingview.types import Trend
from config import settings
from market_data import get_anual_high_and_low, get_semester_high_and_low
from models import StrategyContext
from strategy import calc_strategy_score, get_high_and_low, initialize_ipda_target_elements, tick_broke_fractal


api_key = settings.TEST_BINANCE_API_KEY
api_secret = settings.TEST_BINANCE_API_SECRET
symbol = 'BTCUSDT'
interval="1m"

feed = WebSocketBinanceMarketDataProvider(api_key, api_secret, symbol, interval)
context = StrategyContext(start=datetime(2010, 1, 1))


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
    # Convertir los datos de entrada en una vela
    tick = Candle.from_binance(msg)
    
    # 1. Chequear si la data no ha roto los límites del fractal
    if tick_broke_fractal(tick):
        feed.stop()

    # 4. Marcar zonas/elementos prioritarios de liquidez del IPDA
    initialize_ipda_target_elements(context)
    
    # 5. Obtener puntuación de indicadores
    score = calc_strategy_score(tick, context)
    if score > 50:
        # 6. Hacer entrada
        pass

   

def main():
    feed.on_kline = luis_strategy_4h_operative
    feed.start()
    feed.wait()


if __name__ == "__main__":
   main()