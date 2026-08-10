from binance import Client
from luarix_trading.brokers.account_data.base import AccountDataProvider


class BinanceAccountDataProvider(AccountDataProvider):

    def __init__(self, client: Client):
        self.client = client

    def get_balance(self, market: str = "spot") -> dict[str, float]:
        if market == "futures":
            # `futures_account_balance()` de python-binance. NO verificado
            # contra una cuenta real (solo se pudo probar el camino de
            # Bitunix); si falla, `BinanceAPIException` trae el motivo del
            # exchange, así que el error será legible.
            return {
                item["asset"]: float(item.get("availableBalance") or 0)
                for item in self.client.futures_account_balance()
            }
        # `free` a secas, no `free + locked`: el contrato de
        # `AccountDataProvider.get_balance` es el saldo DISPONIBLE, para que
        # signifique lo mismo en todos los brokers y mercados. Lo reservado
        # en órdenes abiertas no es saldo con el que se pueda entrar.
        account = self.client.get_account()
        return {item["asset"]: float(item["free"]) for item in account.get("balances", [])}

    def get_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[dict]:
        # Binance sí acepta "todas las de la cuenta" en los DOS mercados
        # (`symbol` opcional), a diferencia del spot de Bitunix. `symbol=None`
        # no se pasa como kwarg porque python-binance lo mandaría literal.
        kwargs = {"symbol": symbol} if symbol else {}
        if market == "futures":
            return list(self.client.futures_get_open_orders(**kwargs))
        return list(self.client.get_open_orders(**kwargs))

    def cancel_open_orders(self, market: str = "spot", symbol: str | None = None) -> list[str]:
        # `cancel_all_open_orders`/`futures_cancel_all_open_orders` exigen
        # símbolo, así que se agrupa por par a partir del listado. Además el
        # listado previo es lo que permite devolver los ids exactos.
        orders = self.get_open_orders(market, symbol)
        by_symbol: dict[str, list[str]] = {}
        for order in orders:
            by_symbol.setdefault(order["symbol"], []).append(str(order["orderId"]))
        for sym in by_symbol:
            if market == "futures":
                self.client.futures_cancel_all_open_orders(symbol=sym)
            else:
                self.client.cancel_all_open_orders(symbol=sym)
        return [order_id for ids in by_symbol.values() for order_id in ids]
