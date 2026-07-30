"""Stage 1 de "órdenes independientes" (Entry+TP+SL, ver el plan de Trade/
PositionManager) -- cubre exclusivamente la capa de brokers: que
`PaperBroker.place_order()` sepa construir una orden STOP_LOSS_LIMIT
independiente (no ligada a un OCO), que se llene igual que cualquier otra
orden de stop, y que el mecanismo de cancelación de OCO existente
(`_cancel_other_leg`) siga funcionando exactamente igual -- sin tocarlo."""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from app.brokers.binance import BinanceBroker, SymbolFilters
from app.brokers.paper import (
    EngineState,
    OrderSide,
    OrderStatus,
    OrderType,
    PaperBroker,
    PaperOCO,
    PaperOrder,
)
from app.core.models.orders import OrderRequest
from app.core.models.orders import OrderType as CoreOrderType
from app.core.models.signals import Side


def _candle(low=0.0, high=999999.0, open_time=None, symbol="BTCUSDT"):
    """`symbol` incluido desde que `_filled` comprueba que la vela y la orden
    sean del MISMO par (una límite de LTC a 63 se llenaba con la primera vela
    de BTC). El helper acepta velas sin símbolo, pero pasarlo aquí es lo que
    hace que estos tests ejerciten el camino real y no el permisivo."""
    return SimpleNamespace(
        symbol=symbol, low=low, high=high,
        open_time=open_time or datetime(2024, 1, 1, tzinfo=timezone.utc),
    )


class PaperBrokerPlaceOrderStopLossTests(TestCase):
    """`place_order()` con OrderType.STOP_LOSS_LIMIT -- la orden resultante
    debe quedar como independiente (is_oco_leg=False, sin order_list_id
    real), no como parte de un OCO."""

    def test_stop_loss_limit_order_is_created_independent(self):
        broker = PaperBroker()
        order = OrderRequest(
            symbol="BTCUSDT", side=Side.SELL, quantity=1.0,
            order_type=CoreOrderType.STOP_LOSS_LIMIT, price=95.0, stop_price=96.0,
        )
        ack, fills = broker.place_order(order)

        self.assertEqual(fills, [])
        self.assertEqual(len(broker.state.pending_orders), 1)
        paper_order = broker.state.pending_orders[0]
        self.assertEqual(paper_order.type, OrderType.STOP_LOSS_LIMIT)
        self.assertEqual(paper_order.stop_price, Decimal("96.0"))
        self.assertFalse(paper_order.is_oco_leg)
        self.assertEqual(paper_order.order_list_id, -1)

    def test_limit_order_unaffected_by_the_new_branch(self):
        """Regresión: el quirk pre-existente (MARKET/LIMIT ambos terminan
        como PaperOrder tipo LIMIT) no cambia -- solo se tocó lo necesario
        para reconocer STOP_LOSS_LIMIT."""
        broker = PaperBroker()
        order = OrderRequest(symbol="BTCUSDT", side=Side.BUY, quantity=1.0, order_type=CoreOrderType.LIMIT, price=100.0)
        broker.place_order(order)
        paper_order = broker.state.pending_orders[0]
        self.assertEqual(paper_order.type, OrderType.LIMIT)
        self.assertIsNone(paper_order.stop_price)


class PaperBrokerStopLossFillTests(TestCase):
    """`_filled`/`_fill` ya manejaban STOP_LOSS_LIMIT de forma genérica
    (confirmado leyendo el código, no se tocaron) -- estos tests prueban que
    una orden independiente (is_oco_leg=False) efectivamente llena cruzando
    el stop, para BUY y SELL, sin disparar `_cancel_other_leg` (no hay OCO
    del que sea parte)."""

    def test_sell_stop_fills_when_low_crosses_stop_price(self):
        broker = PaperBroker()
        order = PaperOrder(
            symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.STOP_LOSS_LIMIT,
            quantity=Decimal("1"), price=Decimal("95"), stop_price=Decimal("96"),
            order_id=1, status=OrderStatus.NEW,
        )
        broker.state.pending_orders.append(order)

        self.assertTrue(broker._filled(order, _candle(low=95.5, high=97.0)))
        broker._fill(order, _candle(low=95.5, high=97.0))

        self.assertEqual(order.status, OrderStatus.FILLED)
        self.assertEqual(order.fill_price, Decimal("96"))
        self.assertNotIn(order, broker.state.pending_orders)
        self.assertIn(order, broker.state.filled_orders)

    def test_buy_stop_fills_when_high_crosses_stop_price(self):
        broker = PaperBroker()
        order = PaperOrder(
            symbol="BTCUSDT", side=OrderSide.BUY, type=OrderType.STOP_LOSS_LIMIT,
            quantity=Decimal("1"), price=Decimal("105"), stop_price=Decimal("104"),
            order_id=2, status=OrderStatus.NEW,
        )
        broker.state.pending_orders.append(order)

        self.assertTrue(broker._filled(order, _candle(low=100.0, high=104.5)))
        broker._fill(order, _candle(low=100.0, high=104.5))

        self.assertEqual(order.status, OrderStatus.FILLED)
        self.assertEqual(order.fill_price, Decimal("104"))

    def test_does_not_fill_before_stop_price_is_crossed(self):
        broker = PaperBroker()
        order = PaperOrder(
            symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.STOP_LOSS_LIMIT,
            quantity=Decimal("1"), price=Decimal("95"), stop_price=Decimal("96"),
            order_id=3, status=OrderStatus.NEW,
        )
        self.assertFalse(broker._filled(order, _candle(low=97.0, high=99.0)))

    def test_independent_fill_does_not_touch_any_oco(self):
        """Una orden independiente llenando no debe disparar
        `_cancel_other_leg` -- is_oco_leg=False es justamente lo que evita
        eso (ver app/brokers/paper.py::_fill)."""
        broker = PaperBroker()
        entry_oco = PaperOCO(
            list_id=1, symbol="BTCUSDT",
            tp_order=PaperOrder(symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.LIMIT, quantity=Decimal("1"), price=Decimal("110"), order_list_id=1, is_oco_leg=True),
            sl_order=PaperOrder(symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.STOP_LOSS_LIMIT, quantity=Decimal("1"), stop_price=Decimal("90"), order_list_id=1, is_oco_leg=True),
            active=True, created_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        )
        broker.state.oco_orders.append(entry_oco)
        broker.state.pending_orders.extend([entry_oco.tp_order, entry_oco.sl_order])

        independent_sl = PaperOrder(
            symbol="ETHUSDT", side=OrderSide.SELL, type=OrderType.STOP_LOSS_LIMIT,
            quantity=Decimal("1"), price=Decimal("95"), stop_price=Decimal("96"),
            order_id=99, status=OrderStatus.NEW,
        )
        broker.state.pending_orders.append(independent_sl)

        broker._fill(independent_sl, _candle(low=95.5, high=97.0))

        # El OCO de BTCUSDT sigue intacto -- una orden independiente de OTRO
        # symbol llenando no debe cancelar nada ajeno.
        self.assertTrue(entry_oco.active)
        self.assertIn(entry_oco.tp_order, broker.state.pending_orders)
        self.assertIn(entry_oco.sl_order, broker.state.pending_orders)


class OcoCancelOtherLegRegressionTests(TestCase):
    """Regresión pura: el mecanismo de cancelación de OCO (`_cancel_other_leg`,
    el único "cancelar hermana" que existe hoy) sigue funcionando exactamente
    igual -- no se tocó como parte de este trabajo."""

    def test_tp_fill_cancels_pending_sl_leg(self):
        broker = PaperBroker()
        tp = PaperOrder(symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.LIMIT, quantity=Decimal("1"), price=Decimal("110"), order_id=10, order_list_id=1, is_oco_leg=True, status=OrderStatus.NEW)
        sl = PaperOrder(symbol="BTCUSDT", side=OrderSide.SELL, type=OrderType.STOP_LOSS_LIMIT, quantity=Decimal("1"), stop_price=Decimal("90"), order_id=11, order_list_id=1, is_oco_leg=True, status=OrderStatus.NEW)
        oco = PaperOCO(list_id=1, symbol="BTCUSDT", tp_order=tp, sl_order=sl, active=True, created_at=datetime(2024, 1, 1, tzinfo=timezone.utc))
        broker.state.oco_orders.append(oco)
        broker.state.pending_orders.extend([tp, sl])

        broker._fill(tp, _candle(low=109.0, high=111.0))

        self.assertEqual(tp.status, OrderStatus.FILLED)
        self.assertEqual(sl.status, OrderStatus.CANCELED)
        self.assertNotIn(sl, broker.state.pending_orders)
        self.assertFalse(oco.active)


class BinanceBuildOrderPayloadStopLossTests(TestCase):
    """`_build_order_payload()` -- solo el shape del dict, sin llamar a la
    API real (BinanceBroker.__init__ no hace red; connect()/place_order() sí,
    y no se ejercen acá)."""

    def _broker(self) -> BinanceBroker:
        return BinanceBroker(api_key="test", api_secret="test")

    def test_stop_loss_limit_payload_shape(self):
        broker = self._broker()
        filters = SymbolFilters(step_size="0.001", tick_size="0.01", min_notional=10.0)
        order = OrderRequest(
            symbol="BTCUSDT", side=Side.SELL, quantity=1.0,
            order_type=CoreOrderType.STOP_LOSS_LIMIT, price=95.0, stop_price=96.0,
        )
        payload = broker._build_order_payload(order, filters)

        self.assertEqual(payload["type"], "STOP_LOSS_LIMIT")
        self.assertEqual(payload["price"], 95.0)
        self.assertEqual(payload["stopPrice"], 96.0)
        self.assertEqual(payload["timeInForce"], "GTC")

    def test_stop_loss_limit_requires_price_and_stop_price(self):
        broker = self._broker()
        filters = SymbolFilters()
        order = OrderRequest(symbol="BTCUSDT", side=Side.SELL, quantity=1.0, order_type=CoreOrderType.STOP_LOSS_LIMIT, price=95.0, stop_price=None)
        with self.assertRaises(ValueError):
            broker._build_order_payload(order, filters)

    def test_limit_payload_unaffected(self):
        broker = self._broker()
        filters = SymbolFilters(step_size="0.001", tick_size="0.01")
        order = OrderRequest(symbol="BTCUSDT", side=Side.BUY, quantity=1.0, order_type=CoreOrderType.LIMIT, price=100.0)
        payload = broker._build_order_payload(order, filters)
        self.assertEqual(payload["type"], "LIMIT")
        self.assertNotIn("stopPrice", payload)


class BrokerCapabilityFlagTests(TestCase):
    """`supports_independent_orders` por broker -- decisiones ya acordadas
    con el usuario (Kucoin no existe, Bitunix se deja fuera por ahora)."""

    def test_paper_broker_supports_independent_orders(self):
        self.assertTrue(PaperBroker().supports_independent_orders)

    def test_binance_broker_supports_independent_orders(self):
        self.assertTrue(BinanceBroker(api_key="test", api_secret="test").supports_independent_orders)

    def test_bitunix_broker_supports_independent_orders_but_not_native_oco(self):
        """Bitunix cambió de bando, y por eso este test cambió de nombre.

        Antes declaraba `supports_independent_orders = False` con el motivo
        "cancel_order()/update_order() tienen bugs confirmados (construyen
        OrderAck con kwargs que no existen)". Esos bugs están arreglados
        (`app/brokers/bitunix.py`), así que el camino independiente -- que solo
        necesita `place_order`/`cancel_order` -- ya es viable, y es el ÚNICO
        viable: `place_oco_order` sigue levantando NotImplementedError porque
        su API no expone OCO.

        Los dos flags juntos son lo que hace que el motor acierte solo: pide
        OCO, ve `supports_oco = False`, y coloca TP+SL como dos órdenes
        normales cancelando la hermana él mismo (ver
        `execution_report_bridge._downgrade_if_no_oco`)."""
        from app.brokers.bitunix import BitunixBroker
        broker = BitunixBroker(api_key="test", api_secret="test")
        self.assertTrue(broker.supports_independent_orders)
        self.assertFalse(broker.supports_oco)
