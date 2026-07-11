from datetime import datetime
from pydantic import BaseModel, Field


class BacktestRequest(BaseModel):
    start: datetime = Field(..., description="Fecha de inicio del backtest")
    broker: str = Field(default="PAPER", description="Broker fuente de datos historicos")
    fractal_high: float = Field(..., description="Alto del fractal")
    fractal_low: float = Field(..., description="Bajo del fractal")
    symbol: str = Field(default="BTCUSDT", description="Par a testear")
    initial_capital: float = Field(default=10000.0, description="Capital inicial")
    ws_client_id: str | None = Field(default=None, description="Si se envía, el backtest corre en segundo plano y el resultado se envía por WebSocket a /ws/{client_id}")


class BacktestResponse(BaseModel):
    stats: dict


class AsyncResponse(BaseModel):
    status: str
    client_id: str | None = None
