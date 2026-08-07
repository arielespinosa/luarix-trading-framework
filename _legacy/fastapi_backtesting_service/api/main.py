import asyncio
import threading
from datetime import datetime

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from app.brokers.credentials import BrokerCredentials
from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.paper import PaperBroker
from app.core.models.market import Fractal
from app.tradingview.types import Trend
from app.backtester import LocalBacktester
from app.contexts import IPDAStrategyContext
from app.strategies import IPDAStrategy
from config import settings

from .schemas import BacktestRequest

app = FastAPI(title="Nexora Backtesting API")

# Canal WebSocket fijo: todos los resultados se envían acá
TEST_WS = "/ws/test"
_ws_connection: WebSocket | None = None
_ws_lock = threading.Lock()


HTML_PATH = "backtesting/api/templates/test_ws.html"

@app.get("/test-ws", response_class=HTMLResponse)
def show_test_page():
    with open(HTML_PATH, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.websocket(TEST_WS)
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    global _ws_connection
    with _ws_lock:
        _ws_connection = websocket
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        with _ws_lock:
            _ws_connection = None


def send_result(data: dict) -> None:
    global _ws_connection
    with _ws_lock:
        ws = _ws_connection
    if ws is None:
        return
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(ws.send_json(data))
        loop.close()
    except Exception:
        with _ws_lock:
            _ws_connection = None


def run_backtest_async(request: BacktestRequest) -> None:
    try:
        broker_name = request.broker.upper()
        if broker_name == "PAPER":
            broker = PaperBroker(initial_balance=request.initial_capital, speed=0.0)
            broker.prepare_data(request.symbol)
        elif broker_name == "BINANCE":
            broker = BrokerFactory.get_broker(
                AvailableBrokers.BINANCE,
                credentials=BrokerCredentials(
                    api_key=settings.BINANCE_API_KEY, api_secret=settings.BINANCE_API_SECRET,
                    test_api_key=settings.TEST_BINANCE_API_KEY, test_api_secret=settings.TEST_BINANCE_API_SECRET,
                ),
                trading_mode=settings.TRADING_MODE, allow_live_trading=settings.ALLOW_LIVE_TRADING,
            )
        else:
            send_result({"type": "error", "detail": f"Broker '{request.broker}' no soportado."})
            return

        start_naive = request.start.replace(tzinfo=None)

        fractal = Fractal(
            high=request.fractal_high, low=request.fractal_low,
            trend=Trend.BULLISH, start_date=start_naive,
        )
        context = IPDAStrategyContext(
            symbol=request.symbol, capital=request.initial_capital,
            start=start_naive, fractal=fractal,
        )
        strategy = IPDAStrategy(symbol=request.symbol, broker=broker, context=context)
        broker.on_execution_report = strategy.on_order_status_change
        broker.on_kline = strategy.on_kline

        engine = LocalBacktester(
            symbol=request.symbol, start_backtesting_date=start_naive,
            strategy=strategy, broker=broker,
        )
        stats = engine.run_backtest()
        send_result({"type": "result", "stats": stats.to_dict()})

    except Exception as e:
        send_result({"type": "error", "detail": str(e)})


@app.post("/backtest")
def run_backtest(request: BacktestRequest):
    thread = threading.Thread(target=run_backtest_async, args=(request,), daemon=True)
    thread.start()
    return {"status": "processing", "websocket": TEST_WS}
