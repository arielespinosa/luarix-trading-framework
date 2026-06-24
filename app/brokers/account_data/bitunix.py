from bitunix import BitunixClient

from app.brokers.account_data.base import AccountDataProvider


class BitunixAccountDataProvider(AccountDataProvider):

    def __init__(self, client: BitunixClient):
        self.client = client

    def get_balance(self) -> dict[str, float]:
        raw = self.client.get_account_balance()
        data = raw.get("data", []) if isinstance(raw, dict) else []
        return {item["asset"]: float(item["available"]) for item in data if "asset" in item}
