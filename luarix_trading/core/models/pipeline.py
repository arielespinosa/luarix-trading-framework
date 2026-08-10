from dataclasses import dataclass, field
from typing import Literal

from luarix_trading.core.models.orders import Fill, OrderAck, OrderPlan, OrderRequest, TradeIntent
from luarix_trading.core.models.risks import RiskResult
from luarix_trading.core.models.signals import Signal


TradingMode = Literal["paper", "testnet", "live"]


@dataclass
class PipelineConfig:
    symbol: str
    timeframe: str
    mode: TradingMode = "paper"
    candle_limit: int = 200
    sleep_seconds: int = 60
    dry_run: bool = False
    kill_switch_path: str | None = None


@dataclass
class PipelineRunResult:
    signal: Signal | None
    intent: TradeIntent | None = None
    risk_result: RiskResult | None = None
    order: OrderRequest | None = None
    ack: OrderAck | None = None
    fills: list[Fill] = field(default_factory=list)
    plan: OrderPlan | None = None
    plan_results: list[tuple[OrderAck, list[Fill]]] = field(default_factory=list)
    portfolio_summary: dict | None = None
    skipped_reason: str | None = None
