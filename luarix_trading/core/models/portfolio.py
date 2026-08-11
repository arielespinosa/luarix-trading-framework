from dataclasses import dataclass
from luarix_trading.core.models.market import MarketSnapshot
from luarix_trading.core.models.orders import Fill
from luarix_trading.core.models.signals import Side


@dataclass
class Position:
    symbol: str
    quantity: float = 0.0
    avg_price: float = 0.0

    def market_value(self, price: float) -> float:
        return self.quantity * price

    def unrealized_pnl(self, price: float) -> float:
        return (price - self.avg_price) * self.quantity


class Portfolio:

    def __init__(self, initial_cash: float, quote_asset: str = "USDT"):
        self.initial_cash = initial_cash
        self.initial_day_equity = initial_cash
        self.cash = initial_cash
        self.quote_asset = quote_asset
        self.positions: dict[str, Position] = {}
        self.realized_pnl = 0.0
        self.total_fees = 0.0

    def apply_fill(self, fill: Fill):
        if fill.side == Side.BUY:
            self.apply_buy(fill.symbol, fill.quantity, fill.price, fill.fee)
        elif fill.side == Side.SELL:
            self.apply_sell(fill.symbol, fill.quantity, fill.price, fill.fee)
        else:
            raise ValueError(f"Unsupported fill side: {fill.side}")

    def apply_buy(self, symbol: str, quantity: float, price: float, fee: float = 0.0):
        if quantity <= 0 or price <= 0:
            raise ValueError("Quantity and price must be positive")

        cost = quantity * price + fee
        if cost > self.cash:
            raise ValueError("Insufficient cash")

        self.cash -= cost
        self.total_fees += fee

        position = self.positions.get(symbol)
        if position is None:
            self.positions[symbol] = Position(symbol=symbol, quantity=quantity, avg_price=price)
            return

        total_cost = position.avg_price * position.quantity
        new_quantity = position.quantity + quantity
        position.avg_price = (total_cost + quantity * price) / new_quantity
        position.quantity = new_quantity

    def apply_sell(self, symbol: str, quantity: float, price: float, fee: float = 0.0):
        if quantity <= 0 or price <= 0:
            raise ValueError("Quantity and price must be positive")

        position = self.positions.get(symbol)
        if position is None or position.quantity < quantity:
            raise ValueError("Not enough position")

        proceeds = quantity * price - fee
        pnl = (price - position.avg_price) * quantity - fee

        self.cash += proceeds
        self.realized_pnl += pnl
        self.total_fees += fee
        position.quantity -= quantity

        if position.quantity <= 0:
            del self.positions[symbol]

    def equity(self, market: MarketSnapshot) -> float:
        total = self.cash
        for symbol, position in self.positions.items():
            total += position.market_value(market.prices.get(symbol, position.avg_price))
        return total

    def unrealized_pnl(self, market: MarketSnapshot) -> float:
        return sum(position.unrealized_pnl(market.prices.get(symbol, position.avg_price)) for symbol, position in self.positions.items())

    def asset_exposure(self, symbol: str, market: MarketSnapshot) -> float:
        equity = self.equity(market)
        if equity <= 0:
            return 0.0

        position = self.positions.get(symbol)
        if position is None:
            return 0.0

        price = market.prices.get(symbol, position.avg_price)
        return position.market_value(price) / equity

    def projected_asset_exposure(
        self,
        symbol: str,
        added_notional: float,
        market: MarketSnapshot,
    ) -> float:
        equity = self.equity(market)
        if equity <= 0:
            return 0.0

        current = 0.0
        position = self.positions.get(symbol)
        if position is not None:
            current = position.market_value(market.prices.get(symbol, position.avg_price))
        return (current + added_notional) / equity

    def daily_pnl_pct(self, market: MarketSnapshot) -> float:
        if self.initial_day_equity <= 0:
            return 0.0
        current_equity = self.equity(market)
        return (current_equity - self.initial_day_equity) / self.initial_day_equity

    def summary(self, market: MarketSnapshot) -> dict:
        return {
            "cash": self.cash,
            "realized_pnl": self.realized_pnl,
            "unrealized_pnl": self.unrealized_pnl(market),
            "equity": self.equity(market),
            "total_fees": self.total_fees,
            "positions": {
                symbol: {
                    "quantity": position.quantity,
                    "avg_price": position.avg_price,
                    "market_value": position.market_value(market.prices.get(symbol, position.avg_price)),
                }
                for symbol, position in self.positions.items()
            },
        }
