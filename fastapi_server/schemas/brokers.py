from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class BrokerId(str, Enum):
    BINANCE = "binance"
    BITUNIX = "bitunix"


class CandlesRequest(BaseModel):
    broker: BrokerId
    symbol: str
    interval: str
    start_date: datetime
    end_date: datetime
    testnet: bool = False
