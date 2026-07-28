from binance import Client
from app.brokers.account_data.base import AccountDataProvider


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
