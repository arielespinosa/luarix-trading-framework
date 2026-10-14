from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# `Side` salio a luarix-exchange-library (lo usan todas las ordenes). Se
# reexporta: `luarix_trading.core.models.signals.Side` es el MISMO enum.
from luarix_exchange.models.orders import Side


@dataclass(frozen=True)
class Signal:
    symbol: str
    side: Side
    confidence: float
    strategy_name: str
    timeframe: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = field(default_factory=dict)
