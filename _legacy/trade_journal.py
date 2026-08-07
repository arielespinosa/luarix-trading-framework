import json
import os
from datetime import datetime, timezone

from app.core.models.market import Candle
from app.contexts import Entry


_DT_FMT = "%Y-%m-%d %H:%M:%S"


def _enum_val(v) -> str | int | None:
    if v is None:
        return None
    return v.value if hasattr(v, "value") else str(v)


def _ts_str(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime(_DT_FMT)
    return str(v)


def _serialize_equal_level(el) -> dict | None:
    if el is None:
        return None
    return {
        "price": el.price,
        "bullish": el.bullish,
        "first_index": el.first_index,
        "second_index": el.second_index,
        "first_time": _ts_str(el.first_time),
        "second_time": _ts_str(el.second_time),
    }


def _serialize_order_block(ob) -> dict | None:
    if ob is None:
        return None
    return {
        "top": ob.top,
        "bottom": ob.bottom,
        "direction": ob.direction,
        "timestamp": _ts_str(ob.timestamp),
        "bar_index": ob.bar_index,
        "mitigated": ob.mitigated,
    }



def _serialize_candle(candle: Candle) -> dict:
    return {
        "open_time": _ts_str(candle.open_time),
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
    }



class TradeJournal:
    def __init__(self, symbol: str, log_dir: str = "logs"):
        self.symbol = symbol
        os.makedirs(log_dir, exist_ok=True)
        self.path = os.path.join(log_dir, f"{symbol}_journal.json")

    def _load(self) -> dict:
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("trades"), list):
                data["trades"] = {str(t["trade_id"]): t for t in data["trades"] if "trade_id" in t}
            return data
        return {"symbol": self.symbol, "trades": {}}

    def _save(self, data: dict) -> None:
        print(self.path)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)

    def _find_trade(self, data: dict, exchange_order_id: str) -> dict | None:
        return data["trades"].get(str(exchange_order_id))

    def log_entry_placed(self, entry: Entry, slot: str, candle: Candle, score: int, structure: dict) -> None:
        data = self._load()
        now = _ts_str(candle.open_time)
        trade = {
            "trade_id": entry.exchange_order_id or entry.client_order_id or f"{slot}_{now}",
            "entry_slot": slot,
            "side": _enum_val(entry.side),
            "status": "NEW",
            "signal": {
                "datetime": now,
                "candle_4h": _serialize_candle(candle),
                "score": score,
                "setup": {
                    "order_block": _serialize_order_block(structure.get("order_block")),
                    "equal_level": _serialize_equal_level(structure.get("equal")),
                    "stoch_divergence": {
                        "active": structure.get("divergence") is not None,
                        "type": _enum_val(structure.get("divergence")),
                    },
                    "stoch_oversold": structure.get("stochastic_in_over_sell", False),
                    "stoch_overbought": structure.get("stochastic_in_over_buy", False),
                    "bb50_entry": structure.get("bb50_entry", False),
                    "ema_value": structure.get("ema_value"),
                },
            },
            "entry": {
                "limit_price": entry.price,
                "quantity": entry.quantity,
                "client_order_id": entry.client_order_id,
                "exchange_order_id": entry.exchange_order_id,
            },
            "fill": None,
            "result": None,
            "events": [
                {
                    "event_type": "ENTRY_PLACED",
                    "datetime": now,
                    "candle_4h_open_time": _ts_str(candle.open_time),
                    "data": {
                        "limit_price": entry.price,
                        "quantity": entry.quantity,
                        "status": "WAITING",
                    },
                }
            ],
        }
        trade_id = trade["trade_id"]
        data["trades"][str(trade_id)] = trade
        self._save(data)

    def log_entry_filled(
        self,
        entry: Entry,
        fill_price: float,
        tp_price: float,
        sl_price: float,
        candle: Candle,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        now = _ts_str(candle.open_time)
        trade["status"] = "FILLED"
        trade["fill"] = {
            "datetime": now,
            "fill_price": fill_price,
            "tp_price": tp_price,
            "sl_price": sl_price,
        }
        trade["events"].append({
            "event_type": "ENTRY_FILLED",
            "datetime": now,
            "data": {
                "fill_price": fill_price,
                "tp_price": tp_price,
                "sl_price": sl_price,
                "status": "FILLED",
            },
        })
        self._save(data)

    def log_tp_sl_updated(
        self,
        entry: Entry,
        new_tp: float,
        new_sl: float,
        candle: Candle,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        prev_tp = trade["fill"]["tp_price"] if trade.get("fill") else None
        prev_sl = trade["fill"]["sl_price"] if trade.get("fill") else None
        if trade.get("fill"):
            trade["fill"]["tp_price"] = new_tp
            trade["fill"]["sl_price"] = new_sl
        trade["events"].append({
            "event_type": "TP_SL_UPDATED",
            "datetime": _ts_str(candle.open_time),
            "candle_4h_open_time": _ts_str(candle.open_time),
            "data": {
                "tp_prev": prev_tp,
                "tp_new": new_tp,
                "sl_prev": prev_sl,
                "sl_new": new_sl,
                "candle_4h": {
                    "open_time": _ts_str(candle.open_time),
                    "open": candle.open,
                    "high": candle.high,
                    "low": candle.low,
                    "close": candle.close,
                },
            },
        })
        self._save(data)

    def log_tp_executed(
        self,
        entry: Entry,
        exit_price: float,
        candle: Candle | None = None,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        now = _ts_str(candle.open_time) if candle else ""
        trade["status"] = "TAKED"
        trade["result"] = {
            "outcome": "TP",
            "exit_price": exit_price,
            "datetime": now,
            "candle_4h": _serialize_candle(candle) if candle else None,
        }
        trade["events"].append({
            "event_type": "TP_EXECUTED",
            "datetime": now,
            "data": {
                "exit_price": exit_price,
                "status": "TAKED",
            },
        })
        self._save(data)

    def log_sl_executed(
        self,
        entry: Entry,
        exit_price: float,
        candle: Candle | None = None,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        now = _ts_str(candle.open_time) if candle else ""
        trade["status"] = "STOP_LOSS_BROKEN"
        trade["result"] = {
            "outcome": "SL",
            "exit_price": exit_price,
            "datetime": now,
            "candle_4h": _serialize_candle(candle) if candle else None,
        }
        trade["events"].append({
            "event_type": "SL_EXECUTED",
            "datetime": now,
            "data": {
                "exit_price": exit_price,
                "status": "STOP_LOSS_BROKEN",
            },
        })
        self._save(data)
