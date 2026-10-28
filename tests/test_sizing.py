# -*- coding: utf-8 -*-
"""`calc_quantity_fixed`: monto fijo en USD por orden, sin componer con el
capital -- mismo criterio que `order_cash` del oraculo de paridad
`tv_parity/tv_broker.py`."""

import unittest

from luarix_trading.core.sizing import calc_quantity, calc_quantity_fixed


class CalcQuantityFixedTests(unittest.TestCase):
    def test_divides_the_dollar_amount_by_price(self):
        self.assertEqual(calc_quantity_fixed(price=100.0, dollar_amount=100.0), 1.0)
        self.assertEqual(calc_quantity_fixed(price=50.0, dollar_amount=100.0), 2.0)

    def test_rounds_by_the_same_price_tiers_as_calc_quantity(self):
        self.assertEqual(calc_quantity_fixed(price=20000.0, dollar_amount=100.0),
                          round(100.0 / 20000.0, 4))
        self.assertEqual(calc_quantity_fixed(price=1500.0, dollar_amount=100.0),
                          round(100.0 / 1500.0, 3))

    def test_does_not_depend_on_capital_unlike_calc_quantity(self):
        # Mismo monto nominal (100 USD), pero calc_quantity_fixed no sabe de
        # capital -- a diferencia de calc_quantity, que SI lo necesita.
        fixed = calc_quantity_fixed(price=100.0, dollar_amount=100.0)
        percent = calc_quantity(price=100.0, capital=100.0, percent=0.99)
        self.assertEqual(fixed, 1.0)
        self.assertNotEqual(fixed, percent)


class DecimalsOverrideTests(unittest.TestCase):
    """`decimals` (del step real del exchange, `Broker.quantity_decimals`) pisa
    el heuristico por precio -- el caso que divergia de TradingView: un ETH a
    ~300 USD con el heuristico daba 2 decimales (0.0001 -> 0.0), pero Binance
    usa 4 (step 0.0001), igual que TradingView."""

    def test_decimals_overrides_the_price_tier(self):
        # Precio < 1000 -> el heuristico redondearia a 2 (0.33); con decimals=4
        # se queda a 4 como el exchange real.
        self.assertEqual(calc_quantity_fixed(price=282.0, dollar_amount=100.0), 0.35)
        self.assertEqual(calc_quantity_fixed(price=282.0, dollar_amount=100.0, decimals=4),
                         round(100.0 / 282.0, 4))
        self.assertEqual(calc_quantity(price=282.0, capital=100.0, percent=0.99, decimals=4),
                         round(100.0 * 0.99 / 282.0, 4))

    def test_none_keeps_the_price_heuristic(self):
        self.assertEqual(calc_quantity_fixed(price=282.0, dollar_amount=100.0, decimals=None),
                         calc_quantity_fixed(price=282.0, dollar_amount=100.0))


if __name__ == "__main__":
    unittest.main()
