from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BrokerCredentials:
    """Par de credenciales API (producción + testnet) para un broker.

    Reemplaza la lectura directa de `config.settings` dentro de
    `BrokerFactory` -- ahora quien llama a `BrokerFactory.get_broker`
    es responsable de resolver estos valores (típicamente desde
    variables de entorno / Django settings) y pasarlos explícitamente,
    para que `app` (paquete instalable) no dependa del módulo `config`
    de la raíz del repo.
    """
    api_key: str = ""
    api_secret: str = ""
    test_api_key: str = ""
    test_api_secret: str = ""

    def resolve(self, testnet: bool) -> tuple[str, str]:
        """Devuelve (api_key, api_secret) según el entorno."""
        if testnet:
            return self.test_api_key, self.test_api_secret
        return self.api_key, self.api_secret
