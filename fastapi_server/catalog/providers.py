from fastapi_server.catalog.binance_data import load_binance_data
from fastapi_server.schemas.catalog import ProviderOut

_binance_data = load_binance_data()

PROVIDERS: list[ProviderOut] = [
    ProviderOut(
        id="binance",
        name="Binance",
        description="Datos de mercado spot de Binance (klines públicos, sin autenticación).",
        assets=_binance_data["symbols"],
        intervals=_binance_data["intervals"],
    ),
]

PROVIDER_IDS: set[str] = {provider.id for provider in PROVIDERS}
