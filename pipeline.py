import time
from binance import ThreadedWebsocketManager
from app.brokers.market_data.binance import WebSocketBinanceMarketDataProvider
from app.core.models.market import Candle
from config import settings
from strategy import calc_strategy_score, tick_broke_fractal


api_key = settings.TEST_BINANCE_API_KEY
api_secret = settings.TEST_BINANCE_API_SECRET
symbol = 'BTCUSDT'
interval="1m"

feed = WebSocketBinanceMarketDataProvider(api_key, api_secret, symbol, interval)

strategy_store = None

def luis_strategy_pipeline(msg):

    print(msg)

    # Convertir los datos de entrada en una vela
    tick = Candle.from_binance(msg)
    
    # 1. Chequear si la data no ha roto los límites del fractal
    if tick_broke_fractal(tick):
        feed.stop()

    # 2. Obtener puntuación de indicadores
    score = calc_strategy_score(tick)
    if score > 50:
        # 3. Hacer entrada

   

def main():
    feed.on_kline = luis_strategy_pipeline
    feed.start()
    feed.wait()


if __name__ == "__main__":
   main()