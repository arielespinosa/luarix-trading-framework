# -*- coding: utf-8 -*-
"""`PaperBroker.mark_to_market_equity` -- el capital real (caja + valor de
mercado de lo abierto), no solo la caja.

El bug que esto fija: `get_balance()["USDT"]` a secas no es el capital de un
simulador que opera al contado -- vender (abrir un corto) acredita el
importe en USDT de inmediato, así que una posición corta todavía abierta
deja la caja inflada con el producto de una venta que aún no se recompró.

Caso real que lo destapó: una corrida que terminó con UN corto abierto de
0,045 BTC @ 66.699 informaba `final_capital = 12.998` sobre 10.000
iniciales -- +30% con CERO operaciones cerradas. Con la posición valorada a
mercado, la misma corrida da ~9.997: los 10.000 menos la comisión de abrir.
Ver `docs/plans/bugs.md`.
"""

import unittest
from decimal import Decimal

from luarix_trading.brokers.paper import OrderSide, PaperBroker, PaperPosition
from datetime import datetime, timezone


def _open_position(broker: PaperBroker, *, side: OrderSide, quantity: str, entry_price: str) -> None:
    """Agrega una posición abierta directamente al estado del broker -- sin
    pasar por `place_order`/`_fill` (mecánica de matching no relevante para
    esto): `mark_to_market_equity` es una función pura sobre
    `self._balance`/`self.state.positions`, así que alcanza con darle
    exactamente ese estado."""
    broker.state.positions.append(PaperPosition(
        symbol="BTCUSDT", side=side, quantity=Decimal(quantity), entry_price=Decimal(entry_price),
        entry_time=datetime.now(timezone.utc), order_id=1,
    ))


class MarkToMarketEquityTests(unittest.TestCase):
    def test_flat_equity_equals_cash(self):
        """Sin ninguna posición abierta, el capital real es exactamente la
        caja -- caso base, sin exposición que valorar."""
        broker = PaperBroker(initial_balance=10_000.0)
        self.assertEqual(broker.mark_to_market_equity("BTCUSDT", price=66_699.0), 10_000.0)

    def test_open_short_does_not_inflate_equity_with_the_sale_proceeds(self):
        """El caso real documentado: la caja quedó en 12.998,45 (10.000 +
        el importe de la venta corta menos comisión) pero el capital real
        es ~9.997 -- la posición corta resta su valor de mercado, no lo
        suma."""
        broker = PaperBroker(initial_balance=10_000.0)
        broker._balance = 12_998.45  # caja inflada por la venta corta pendiente de recomprar
        _open_position(broker, side=OrderSide.SELL, quantity="0.045", entry_price="66699")

        equity = broker.mark_to_market_equity("BTCUSDT", price=66_699.0)

        self.assertAlmostEqual(equity, 9_996.995, places=2)
        self.assertLess(equity, broker.get_balance()["USDT"])

    def test_open_long_adds_its_market_value_to_cash(self):
        """Un largo abierto SÍ suma su valor de mercado -- la caja ya
        descontó el costo de comprarlo, así que sin sumar la exposición el
        capital real se subestimaría."""
        broker = PaperBroker(initial_balance=10_000.0)
        broker._balance = 6_995.545  # caja ya debitada por el costo + comisión de la compra
        _open_position(broker, side=OrderSide.BUY, quantity="0.045", entry_price="66699")

        equity = broker.mark_to_market_equity("BTCUSDT", price=66_699.0)

        self.assertAlmostEqual(equity, 9_997.0, places=1)

    def test_closed_positions_are_ignored(self):
        broker = PaperBroker(initial_balance=10_000.0)
        _open_position(broker, side=OrderSide.SELL, quantity="0.045", entry_price="66699")
        broker.state.positions[0].closed = True

        self.assertEqual(broker.mark_to_market_equity("BTCUSDT", price=66_699.0), 10_000.0)

    def test_other_symbols_are_ignored(self):
        broker = PaperBroker(initial_balance=10_000.0)
        broker.state.positions.append(PaperPosition(
            symbol="ETHUSDT", side=OrderSide.SELL, quantity=Decimal("1"), entry_price=Decimal("3000"),
            entry_time=datetime.now(timezone.utc), order_id=1,
        ))

        self.assertEqual(broker.mark_to_market_equity("BTCUSDT", price=66_699.0), 10_000.0)


if __name__ == "__main__":
    unittest.main()
