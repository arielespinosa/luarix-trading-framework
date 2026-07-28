from bitunix import BitunixClient

from app.brokers.account_data.base import AccountDataProvider


class BitunixAccountDataProvider(AccountDataProvider):

    def __init__(self, client: BitunixClient):
        self.client = client

    def get_balance(self) -> dict[str, float]:
        raw = self.client.get_account_balance()
        if not isinstance(raw, dict):
            raise RuntimeError(f"Bitunix devolvió una respuesta inesperada al pedir el balance: {raw!r}")

        data = raw.get("data")
        if data is None:
            # Bitunix NUNCA responde con un HTTP de error: cuando rechaza la
            # llamada devuelve 200 con `{"code": ..., "msg": ..., "data":
            # null}`. Antes esto era `raw.get("data", [])`, y el default de
            # `.get()` solo aplica cuando la clave FALTA -- acá está presente
            # con valor null, así que `data` quedaba en `None` y la
            # comprensión de abajo reventaba con "'NoneType' object is not
            # iterable", perdiendo por completo el motivo real (credenciales
            # inválidas, firma mal calculada, o `code=100011 "Trigger IP risk
            # control rules"` cuando la IP no está autorizada en la API key).
            raise RuntimeError(
                f"Bitunix rechazó la consulta de balance — code={raw.get('code')!r} "
                f"msg={raw.get('msg')!r}. Lo más habitual es la whitelist de IPs de la "
                f"API key, o unas credenciales incorrectas."
            )

        return {item["asset"]: float(item["available"]) for item in data if "asset" in item}
