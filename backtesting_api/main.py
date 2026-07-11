import asyncio
import threading
from datetime import datetime

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from app.brokers.base import Broker
from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.paper import PaperBroker
from app.core.models.market import Fractal
from app.core.models.signals import Side
from app.tradingview.types import Trend
from backtester import LocalBacktester
from backtesting.stats import BacktestStats
from contexts import IPDAStrategyContext
from strategies import IPDAStrategy

from .schemas import AsyncResponse, BacktestRequest, BacktestResponse

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
app = FastAPI(title="Nexora Backtesting API")

# Active WebSocket connections: client_id -> WebSocket
active_websockets: dict[str, WebSocket] = {}
connections_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def build_broker(request: BacktestRequest) -> Broker:
    broker_name = request.broker.upper()

    if broker_name == "PAPER":
        broker = PaperBroker(
            initial_balance=request.initial_capital, speed=0.0,
        )
        broker.prepare_data(request.symbol)
    elif broker_name == "BINANCE":
        broker = BrokerFactory.get_broker(AvailableBrokers.BINANCE)
    else:
        raise HTTPException(
            status_code=501, detail=f"Broker '{request.broker}' no soportado como fuente de datos.",
        )
    return broker


def run_backtest_engine(request: BacktestRequest) -> BacktestStats:
    """Execute a full backtest with the given parameters."""
    broker = build_broker(request)
    start_naive = request.start.replace(tzinfo=None)

    fractal = Fractal(
        high=request.fractal_high, low=request.fractal_low, trend=Trend.BULLISH, start_date=start_naive
    )

    context = IPDAStrategyContext(
        symbol=request.symbol, capital=request.initial_capital, start=start_naive, fractal=fractal,
    )

    strategy = IPDAStrategy(
        symbol=request.symbol, broker=broker, context=context,
    )

    broker.on_execution_report = strategy.on_order_status_change
    broker.on_kline = strategy.on_kline

    engine = LocalBacktester(
        symbol=request.symbol, start_backtesting_date=start_naive, strategy=strategy, broker=broker,
    )

    return engine.run_backtest()


def send_via_websocket(client_id: str, data: dict) -> None:
    """Send a dict as JSON through an active WebSocket connection."""
    with connections_lock:
        ws = active_websockets.get(client_id)

    if ws is None:
        return  # client disconnected

    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(ws.send_json(data))
        loop.close()
    except Exception:
        with connections_lock:
            active_websockets.pop(client_id, None)


def run_async_backtest(request: BacktestRequest, client_id: str) -> None:
    """Run the backtest in a background thread and push the result via WebSocket."""
    try:
        stats = run_backtest_engine(request)
        send_via_websocket(
            client_id,
            {"type": "result", "stats": stats.to_dict()},
        )
    except Exception as error:
        send_via_websocket(
            client_id,
            {"type": "error", "detail": str(error)},
        )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

HTML_PATH = "backtesting_api/templates/test_ws.html"

@app.get("/test-ws", response_class=HTMLResponse)
def show_test_page():
    with open(HTML_PATH, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    await websocket.accept()

    with connections_lock:
        active_websockets[client_id] = websocket

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        with connections_lock:
            active_websockets.pop(client_id, None)


@app.post("/backtest")
def run_backtest(request: BacktestRequest):
    # --- Async mode: return immediately, deliver result via WebSocket ---
    if request.ws_client_id:
        client_id = request.ws_client_id
        thread = threading.Thread(
            target=run_async_backtest,
            args=(request, client_id),
            daemon=True,
        )
        thread.start()
        return AsyncResponse(status="processing", client_id=client_id)

    # --- Sync mode: wait for result and return it directly ---
    stats = run_backtest_engine(request)
    return BacktestResponse(stats=stats.to_dict())
