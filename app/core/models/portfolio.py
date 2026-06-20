from dataclasses import dataclass
from app.core.models.market import MarketSnapshot
from app.core.models.orders import Fill
from app.core.models.signals import Side


@dataclass
class Position:
    symbol: str
    qty: float = 0.0
    avg_price: float = 0.0

    def market_value(self, price: float) -> float:
        return self.qty * price

    def unrealized_pnl(self, price: float) -> float:
        return (price - self.avg_price) * self.qty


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

    def apply_buy(self, symbol: str, qty: float, price: float, fee: float = 0.0):
        if qty <= 0 or price <= 0:
            raise ValueError("Quantity and price must be positive")

        cost = qty * price + fee
        if cost > self.cash:
            raise ValueError("Insufficient cash")

        self.cash -= cost
        self.total_fees += fee

        pos = self.positions.get(symbol)
        if pos is None:
            self.positions[symbol] = Position(symbol=symbol, qty=qty, avg_price=price)
            return

        total_cost = pos.avg_price * pos.qty
        new_qty = pos.qty + qty
        pos.avg_price = (total_cost + qty * price) / new_qty
        pos.qty = new_qty

    def apply_sell(self, symbol: str, qty: float, price: float, fee: float = 0.0):
        if qty <= 0 or price <= 0:
            raise ValueError("Quantity and price must be positive")

        pos = self.positions.get(symbol)
        if pos is None or pos.qty < qty:
            raise ValueError("Not enough position")

        proceeds = qty * price - fee
        pnl = (price - pos.avg_price) * qty - fee

        self.cash += proceeds
        self.realized_pnl += pnl
        self.total_fees += fee
        pos.qty -= qty

        if pos.qty <= 0:
            del self.positions[symbol]

    def equity(self, market: MarketSnapshot) -> float:
        total = self.cash
        for symbol, pos in self.positions.items():
            total += pos.market_value(market.prices.get(symbol, pos.avg_price))
        return total

    def unrealized_pnl(self, market: MarketSnapshot) -> float:
        return sum(pos.unrealized_pnl(market.prices.get(symbol, pos.avg_price)) for symbol, pos in self.positions.items())

    def asset_exposure(self, symbol: str, market: MarketSnapshot) -> float:
        equity = self.equity(market)
        if equity <= 0:
            return 0.0

        pos = self.positions.get(symbol)
        if pos is None:
            return 0.0

        price = market.prices.get(symbol, pos.avg_price)
        return pos.market_value(price) / equity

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
        pos = self.positions.get(symbol)
        if pos is not None:
            current = pos.market_value(market.prices.get(symbol, pos.avg_price))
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
                    "qty": pos.qty,
                    "avg_price": pos.avg_price,
                    "market_value": pos.market_value(market.prices.get(symbol, pos.avg_price)),
                }
                for symbol, pos in self.positions.items()
            },
        }
