# -*- coding: utf-8 -*-
"""Las rutas viejas `luarix_trading.brokers.*` / `core.models.{orders,brokers}`
son alias de luarix-exchange-library, no copias (ver `luarix_trading/_alias.py`).

Lo que se fija aqui es la garantia de la que dependen luarix-orchestator y
luarix-web-server mientras migran: que importar por la ruta vieja devuelve
EL MISMO objeto. Si alguna vez fuera una copia, `isinstance(broker, Broker)`
o `side == Side.BUY` fallarian en silencio al mezclar las dos rutas."""

import importlib
import unittest

# Los que no arrastran SDK opcional: se pueden importar en una instalacion base.
SIN_SDK = [
    "brokers.base",
    "brokers.factory",
    "brokers.credentials",
    "brokers.paper",
    "brokers.bitunix_response",
    "brokers.account_data.base",
    "brokers.market_data.provider",
]


class AliasTests(unittest.TestCase):
    def test_los_modulos_de_brokers_son_el_mismo_objeto(self):
        for sub in SIN_SDK:
            with self.subTest(sub):
                viejo = importlib.import_module(f"luarix_trading.{sub}")
                nuevo = importlib.import_module(f"luarix_exchange.{sub}")
                self.assertIs(viejo, nuevo)

    def test_los_modelos_movidos_son_el_mismo_objeto(self):
        from luarix_exchange.models import brokers, market, orders
        from luarix_trading.core.models import brokers as brokers_viejo
        from luarix_trading.core.models import market as market_viejo
        from luarix_trading.core.models import orders as orders_viejo
        from luarix_trading.core.models import signals

        self.assertIs(orders_viejo, orders)
        self.assertIs(brokers_viejo, brokers)
        self.assertIs(market_viejo.Candle, market.Candle)
        self.assertIs(signals.Side, orders.Side)

    def test_paper_broker_por_la_ruta_vieja_cumple_el_contrato_nuevo(self):
        from luarix_exchange.brokers.base import Broker
        from luarix_trading.brokers.paper import PaperBroker

        self.assertIsInstance(PaperBroker(), Broker)


if __name__ == "__main__":
    unittest.main()
