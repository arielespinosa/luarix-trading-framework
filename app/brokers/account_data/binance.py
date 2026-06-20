from binance import Client
from app.brokers.account_data.base import AccountDataProvider


class BinanceAccountDataProvider(AccountDataProvider):

    def __init__(self, client: Client):
        self.client = client

    def get_balance(self) -> dict[str, float]:
        account = self.client.get_account()
        return {item["asset"]: float(item["free"]) + float(item["locked"]) for item in account.get("balances", [])}
