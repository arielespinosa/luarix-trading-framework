import decimal
import math
from dataclasses import dataclass, field

from binance import Client
from binance.exceptions import BinanceAPIException, BinanceOrderException

from app.core.models.orders import Fill, OrderAck, OrderRequest, OrderStatus, OrderType
from app.core.models.signals import Side
from app.brokers.account_data.binance import BinanceAccountDataProvider
from app.brokers.base import Broker
from app.brokers.market_data.binance import BinanceMarketDataProvider


@dataclass
class SymbolFilters:
    step_size: str = "1"
    tick_size: str = "0.01"
    min_notional: float = 10.0


class BinanceBroker(Broker):
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        testnet: bool = True,
        test_order: bool = True,
        trading_mode: str = "paper",
        allow_live_trading: bool = False,
    ):
        self.api_key = api_key
        self.api_secret = api_secret
        self.testnet = testnet
        self.test_order = test_order
        self.trading_mode = trading_mode
        self.allow_live_trading = allow_live_trading
        self.client = Client(self.api_key, self.api_secret, testnet=self.testnet) 
        self.market_data_provider = BinanceMarketDataProvider(client=self.client)
        self.account_data_provider = BinanceAccountDataProvider(client=self.client)
        self._filters_cache: dict[str, SymbolFilters] = {}

    def connect(self) -> None:
        self.client.ping()

    def _client(self) -> Client:
        if self.client is None:
            self.connect()
        return self.client

    # ─────────────────────────────────────────────
    # Market data (minimal — only what the strategy needs)
    # ─────────────────────────────────────────────

    def get_ticker(self, symbol: str) -> float:
        ticker = self._client().get_symbol_ticker(symbol=symbol)
        return float(ticker["price"])

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        return self._client().get_order_book(symbol=symbol, limit=limit)

    # ─────────────────────────────────────────────
    # Account data
    # ─────────────────────────────────────────────

    def get_balance(self) -> dict[str, float]:
        if self.account_data_provider is None:
            self.connect()
        return self.account_data_provider.get_balance()

    def get_positions(self) -> dict:
        return {asset: amount for asset, amount in self.get_balance().items() if amount > 0}

    # ─────────────────────────────────────────────
    # Order execution
    # ─────────────────────────────────────────────

    def place_order(self, order: OrderRequest) -> tuple[OrderAck, list[Fill]]:
        self._validate_pre_trade(order)
        filters = self._get_symbol_filters(order.symbol)
        payload = self._build_order_payload(order, filters)

        try:
            if self.test_order:
                # Validates order against the API without executing — no fills generated.
                self._client().create_test_order(**payload)
                ack = OrderAck(
                    client_order_id=order.client_order_id,
                    symbol=order.symbol,
                    side=order.side,
                    status=OrderStatus.NEW,
                    raw={"test_order": True},
                )
                return ack, []

            raw = self._client().create_order(**payload)

        except (BinanceAPIException, BinanceOrderException) as exc:
            ack = OrderAck(
                client_order_id=order.client_order_id,
                symbol=order.symbol,
                side=order.side,
                status=OrderStatus.REJECTED,
                raw={"error": str(exc)},
            )
            return ack, []

        status = self._map_status(raw.get("status", OrderStatus.FILLED.value))
        ack = OrderAck(
            client_order_id=raw.get("clientOrderId", order.client_order_id),
            symbol=raw.get("symbol", order.symbol),
            side=order.side,
            status=status,
            exchange_order_id=str(raw["orderId"]) if raw.get("orderId") is not None else None,
            raw=raw,
        )
        return ack, self._extract_fills(order, raw)

    def cancel_order(self, symbol: str, order_id: str) -> OrderAck:
        raw = self._client().cancel_order(symbol=symbol, orderId=order_id)
        side = Side(raw["side"]) if raw.get("side") in Side._value2member_map_ else Side.BUY
        return OrderAck(
            client_order_id=raw.get("clientOrderId", order_id),
            symbol=raw.get("symbol", symbol),
            side=side,
            status=self._map_status(raw.get("status", OrderStatus.CANCELED.value)),
            exchange_order_id=str(raw["orderId"]) if raw.get("orderId") is not None else order_id,
            raw=raw,
        )

    # ─────────────────────────────────────────────
    # Symbol filters — one API call per symbol, cached
    # ─────────────────────────────────────────────

    def _get_symbol_filters(self, symbol: str) -> SymbolFilters:
        if symbol in self._filters_cache:
            return self._filters_cache[symbol]

        info = self._client().get_symbol_info(symbol) or {}
        filters = SymbolFilters()

        for f in info.get("filters", []):
            filter_type = f.get("filterType", "")
            if filter_type == "LOT_SIZE":
                filters.step_size = f.get("stepSize", "1")
            elif filter_type == "PRICE_FILTER":
                filters.tick_size = f.get("tickSize", "0.01")
            elif filter_type in ("MIN_NOTIONAL", "NOTIONAL"):
                filters.min_notional = float(f.get("minNotional", 10.0))

        self._filters_cache[symbol] = filters
        return filters

    # ─────────────────────────────────────────────
    # Pre-trade validation
    # ─────────────────────────────────────────────

    def _validate_pre_trade(self, order: OrderRequest) -> None:
        if self.trading_mode == "live" and not self.allow_live_trading:
            raise RuntimeError(
                "Live trading is blocked. Set ALLOW_LIVE_TRADING=true to enable."
            )

    # ─────────────────────────────────────────────
    # Helpers
    # ─────────────────────────────────────────────

    def _build_order_payload(self, order: OrderRequest, filters: SymbolFilters) -> dict:
        quantity = _round_to_step(order.quantity, filters.step_size)
        if quantity <= 0:
            raise ValueError(f"Rounded quantity is 0 for {order.symbol} (step_size={filters.step_size})")

        payload = {
            "symbol": order.symbol,
            "side": order.side.value,
            "type": order.order_type.value,
            "quantity": quantity,
            "newClientOrderId": order.client_order_id,
        }

        if order.order_type == OrderType.LIMIT:
            if order.price is None:
                raise ValueError("Limit orders require price")
            payload["price"] = _round_to_step(order.price, filters.tick_size)
            payload["timeInForce"] = order.time_in_force.value if order.time_in_force else "GTC"

        return payload

    def _extract_fills(self, order: OrderRequest, raw: dict) -> list[Fill]:
        fills = []
        for idx, item in enumerate(raw.get("fills", []), start=1):
            fills.append(
                Fill(
                    symbol=order.symbol,
                    side=order.side,
                    quantity=float(item["qty"]),
                    price=float(item["price"]),
                    fee=float(item.get("commission", 0.0)),
                    fee_asset=item.get("commissionAsset"),
                    client_order_id=raw.get("clientOrderId", order.client_order_id),
                    exchange_order_id=str(raw["orderId"]) if raw.get("orderId") is not None else None,
                    fill_id=str(item.get("tradeId", f"{order.client_order_id}-fill-{idx}")),
                )
            )
        return fills

    def _map_status(self, status: str) -> OrderStatus:
        return OrderStatus.__members__.get(status, OrderStatus.REJECTED)


def _round_to_step(value: float, step: str) -> float:
    step_d = decimal.Decimal(step).normalize()
    value_d = decimal.Decimal(str(value))
    rounded = (value_d / step_d).to_integral_value(rounding=decimal.ROUND_DOWN) * step_d
    return float(rounded)
