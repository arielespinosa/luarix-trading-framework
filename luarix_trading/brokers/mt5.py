from datetime import datetime, timezone
from typing import Callable

import MetaTrader5 as mt5

from luarix_trading.brokers.base import Broker
from luarix_trading.core.models.orders import Entry, Fill, OrderAck, OrderRequest, OrderStatus, OrderType
from luarix_trading.core.models.signals import Side


class MT5Broker(Broker):
    """Broker que conecta con MetaTrader 5 terminal via paquete oficial MetaTrader5.

    Requisitos:
      MT5 terminal instalado, con sesión iniciada y Algo Trading habilitado (Ctrl+E).
    """

    def __init__(
        self,
        login: int,
        password: str,
        server: str,
        path: str | None = None,
        magic: int = 123456,
        lot_multiplier: float = 1.0,
    ):
        self._login = login
        self._password = password
        self._server = server
        self._path = path
        self._magic = magic
        self._lot_multiplier = lot_multiplier
        self._connected = False

        self.on_kline: Callable | None = None
        self.on_execution_report: Callable | None = None

    def connect(self) -> None:
        if not mt5.initialize(path=self._path):
            raise ConnectionError(
                f"MT5 initialize failed (error {mt5.last_error()}). "
                "Asegurate de que el terminal MT5 esté abierto."
            )
        if not mt5.login(self._login, password=self._password, server=self._server):
            raise ConnectionError(
                f"MT5 login failed (error {mt5.last_error()}). "
                "Revisá login/password/server."
            )
        self._connected = True

    # ── Market data ────────────────────────────────────────────────────────

    def list_active(self) -> list:
        symbols = mt5.symbols_get()
        return [s.name for s in symbols] if symbols else []

    def get_ticker(self, symbol: str) -> float:
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            return 0.0
        return float((tick.ask + tick.bid) / 2)

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        return {}

    # ── Account ────────────────────────────────────────────────────────────

    def get_balance(self, market: str = "spot") -> dict[str, float]:
        # `market` se ignora: MT5 expone una única cuenta.
        info = mt5.account_info()
        if info is None:
            return {"USDT": 0.0}
        return {"USDT": float(info.balance)}

    def get_positions(self) -> dict:
        positions = mt5.positions_get()
        if positions is None:
            return {}
        result = {}
        for pos in positions:
            result[pos.ticket] = {
                "ticket": pos.ticket,
                "symbol": pos.symbol,
                "type": "BUY" if pos.type == 0 else "SELL",
                "volume": float(pos.volume),
                "price": float(pos.price_open),
                "sl": float(pos.sl) if pos.sl else None,
                "tp": float(pos.tp) if pos.tp else None,
                "profit": float(pos.profit),
                "magic": pos.magic,
            }
        return result

    # ── Orders ─────────────────────────────────────────────────────────────

    def place_order(self, order: OrderRequest) -> tuple[OrderAck, list[Fill]]:
        symbol = order.symbol
        side = order.side

        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            ack = OrderAck(symbol=symbol, side=side, status=OrderStatus.REJECTED, raw={"error": "symbol not found"})
            return ack, []

        if side == Side.BUY:
            price = float(tick.ask)
            mt5_type = mt5.ORDER_TYPE_BUY
        else:
            price = float(tick.bid)
            mt5_type = mt5.ORDER_TYPE_SELL

        volume = round(order.quantity * self._lot_multiplier, 2)
        if volume <= 0:
            ack = OrderAck(symbol=symbol, side=side, status=OrderStatus.REJECTED, raw={"error": "volume <= 0"})
            return ack, []

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": volume,
            "type": mt5_type,
            "price": price,
            "deviation": 10,
            "magic": self._magic,
            "comment": "nexora",
        }

        result = mt5.order_send(request)
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            ack = OrderAck(
                symbol=symbol, side=side, status=OrderStatus.REJECTED,
                raw={"retcode": result.retcode, "comment": result.comment},
            )
            return ack, []

        # Build ack and fill
        fill_price = float(result.price)
        ack = OrderAck(
            exchange_order_id=str(result.order),
            client_order_id=order.client_order_id,
            symbol=symbol,
            side=side,
            status=OrderStatus.FILLED,
            raw={"ticket": result.order},
        )
        fills = [
            Fill(
                symbol=symbol, side=side,
                quantity=order.quantity,
                price=fill_price,
                fee=0.0,
                exchange_order_id=str(result.order),
                client_order_id=order.client_order_id,
            )
        ]

        # Notificar a la estrategia
        if self.on_execution_report:
            self._emit_fill(ack, fills)

        return ack, fills

    def cancel_order(self, symbol: str, order_id: str, market: str = "spot") -> OrderAck:
        result = mt5.order_send({
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": int(order_id),
        })
        return OrderAck(
            exchange_order_id=order_id, symbol=symbol,
            status=OrderStatus.CANCELED if result.retcode == mt5.TRADE_RETCODE_DONE else OrderStatus.REJECTED,
            raw={"retcode": result.retcode},
        )

    def update_order(self, symbol: str, order_id: str) -> OrderAck:
        return self.cancel_order(symbol, order_id)

    # ── OCO (SL/TP sobre la posición) ──────────────────────────────────────

    def place_oco_order(
        self,
        symbol: str,
        side: Side,
        quantity: float,
        take_profit_price: float,
        stop_price: float,
        stop_limit_price: float,
    ) -> tuple[str, OrderAck, OrderAck]:
        # Buscar la posición abierta para este símbolo
        positions = mt5.positions_get(symbol=symbol)
        if positions is None or len(positions) == 0:
            rejected = OrderAck(symbol=symbol, side=side, status=OrderStatus.REJECTED, raw={"error": "no position"})
            return "", rejected, rejected

        position = positions[0]  # tomamos la primera

        # Armar SL y TP según dirección de la posición
        if position.type == 0:  # BUY
            stop_loss = stop_price
            take_profit = take_profit_price
        else:  # SELL
            stop_loss = stop_price
            take_profit = take_profit_price

        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": position.ticket,
            "symbol": symbol,
            "sl": stop_loss,
            "tp": take_profit,
            "magic": self._magic,
        }

        result = mt5.order_send(request)
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            rejected = OrderAck(
                symbol=symbol, side=side, status=OrderStatus.REJECTED,
                raw={"retcode": result.retcode, "comment": result.comment},
            )
            return "", rejected, rejected

        ack = OrderAck(
            exchange_order_id=str(position.ticket),
            symbol=symbol, side=side,
            status=OrderStatus.NEW,
            raw={"sl": stop_loss, "tp": take_profit},
        )
        return str(position.ticket), ack, ack

    def cancel_oco(self, symbol: str, oco_list_id: int) -> OrderAck:
        positions = mt5.positions_get(symbol=symbol)
        if positions is None or len(positions) == 0:
            return OrderAck(symbol=symbol, status=OrderStatus.CANCELED)

        position = positions[0]
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": position.ticket,
            "symbol": symbol,
            "sl": 0.0,
            "tp": 0.0,
            "magic": self._magic,
        }
        mt5.order_send(request)
        return OrderAck(symbol=symbol, status=OrderStatus.CANCELED)

    def update_oco(self, entry: Entry, new_tp: float, new_sl: float, new_sl_limit: float) -> tuple[str, OrderAck, OrderAck]:
        closing_side = Side.SELL if entry.side == Side.BUY else Side.BUY
        return self.place_oco_order(
            symbol=entry.symbol,
            side=closing_side,
            quantity=entry.quantity,
            take_profit_price=new_tp,
            stop_price=new_sl,
            stop_limit_price=new_sl_limit,
        )

    # ── Helpers ────────────────────────────────────────────────────────────

    def _emit_fill(self, ack: OrderAck, fills: list[Fill]) -> None:
        """Emula el mismo execution report que enviaría Binance para que la estrategia reaccione."""
        if not self.on_execution_report:
            return
        fill = fills[0]
        msg = {
            "e": "executionReport",
            "E": int(datetime.now(timezone.utc).timestamp() * 1000),
            "s": ack.symbol,
            "c": ack.client_order_id or "",
            "S": ack.side.value,
            "o": "MARKET",
            "q": str(fill.quantity),
            "p": str(fill.price),
            "P": "0",
            "F": "0",
            "g": -1,
            "C": "",
            "x": "TRADE",
            "X": "FILLED",
            "r": "NONE",
            "i": ack.exchange_order_id,
            "l": str(fill.quantity),
            "z": str(fill.quantity),
            "L": str(fill.price),
            "n": str(fill.fee),
            "N": "USDT",
            "T": int(datetime.now(timezone.utc).timestamp() * 1000),
            "t": -1,
            "I": ack.exchange_order_id,
        }
        self.on_execution_report(msg)
