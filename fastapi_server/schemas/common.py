from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class OHLCVRequestBase(BaseModel):
    """Campos comunes a toda ejecución de un indicador: de dónde y qué velas traer."""

    symbol: str
    provider: Literal["binance"] = "binance"
    interval: str
    start_date: datetime
    end_date: datetime


COMMON_FIELDS = {"symbol", "provider", "interval", "start_date", "end_date"}
