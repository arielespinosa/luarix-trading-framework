from datetime import datetime

from fastapi import FastAPI, HTTPException

from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.paper import PaperBroker
from app.core.models.market import Fractal
from app.core.models.signals import Side
from app.tradingview.types import Trend
from backtester import LocalBacktester
from contexts import IPDAStrategyContext
from strategies import IPDAStrategy

from .schemas import BacktestRequest, BacktestResponse

app = FastAPI(title="Nexora Backtesting API")


@app.post("/backtest", response_model=BacktestResponse)
def run_backtest(request: BacktestRequest) -> BacktestResponse:
    broker_name = request.broker.upper()

    # Obtener el broker para simular los datos de mercado.
    if broker_name == "PAPER":
        broker = PaperBroker(initial_balance=request.initial_capital, speed=0.0)
        broker.prepare_data(request.symbol)
    elif broker_name == "BINANCE":
        broker = BrokerFactory.get_broker(AvailableBrokers.BINANCE)
    else:
        raise HTTPException(status_code=501, detail=f"Broker '{request.broker}' no soportado como fuente de datos.")

    start_naive = request.start.replace(tzinfo=None)

    # 2. Fractal
    fractal = Fractal(high=request.fractal_high, low=request.fractal_low, trend=Trend.BULLISH, start_date=start_naive)

    # 3. Contexto y estrategia
    context = IPDAStrategyContext(
        symbol=request.symbol, capital=request.initial_capital, start=start_naive, fractal=fractal,
    )
    strategy = IPDAStrategy(symbol=request.symbol, broker=broker, context=context)
    broker.on_execution_report = strategy.on_order_status_change
    broker.on_kline = strategy.on_kline

    # 4. Ejecutar backtest (sin gráfico)
    backtester = LocalBacktester(
        symbol=request.symbol, start_backtesting_date=start_naive, strategy=strategy, broker=broker,
    )

    try:
        stats = backtester.run_backtest()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return BacktestResponse(stats=stats.to_dict())
