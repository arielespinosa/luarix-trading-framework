from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from app.core.models.signals import Side


class OrderType(Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class TimeInForce(Enum):
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"


class OrderStatus(Enum):
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"


@dataclass(frozen=False)
class TradeIntent:
    symbol: str
    side: Side
    quantity: float
    entry_price: float
    stop_loss: float | None
    take_profit: float | None
    risk_amount: float
    strategy_name: str
    confidence: float
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def notional(self) -> float:
        return self.quantity * self.entry_price


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: Side
    quantity: float
    order_type: OrderType = OrderType.MARKET
    price: float | None = None
    time_in_force: TimeInForce | None = None
    client_order_id: str = field(default_factory=lambda: f"tb-{uuid4().hex}")
    strategy_name: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OrderAck:
    client_order_id: str
    symbol: str
    side: Side
    status: OrderStatus
    exchange_order_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Fill:
    symbol: str
    side: Side
    quantity: float
    price: float
    fee: float = 0.0
    fee_asset: str | None = None
    client_order_id: str | None = None
    exchange_order_id: str | None = None
    fill_id: str | None = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def notional(self) -> float:
        return self.quantity * self.price


@dataclass
class OrderPlan:
    entries: list[OrderRequest]
    intent: "TradeIntent"
    splits: list[float] = field(default_factory=lambda: [1.0])


# Backwards-compatible alias while older scripts migrate to OrderRequest.
Order = OrderRequest
