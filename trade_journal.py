import json
import os
from datetime import datetime, timezone

from app.core.models.market import Candle
from contexts import Entry, StrategyContext


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def _enum_val(v) -> str | int | None:
    if v is None:
        return None
    return v.value if hasattr(v, "value") else str(v)


def _ts_str(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat()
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


def _serialize_structure_event(se) -> dict:
    return {
        "structure": _enum_val(se.structure),
        "direction": _enum_val(se.direction),
        "broken_price": se.broken_price,
        "broken_time": _ts_str(se.broken_time),
        "internal": se.internal,
    }


def _serialize_fvg(fvg) -> dict:
    return {
        "top": fvg.top,
        "bottom": fvg.bottom,
        "direction": fvg.direction,
        "filled": fvg.filled,
        "left_time": _ts_str(fvg.left_time),
    }


def _serialize_trend_zone(tz) -> dict:
    return {
        "direction": _enum_val(tz.direction),
        "start_time": _ts_str(tz.start_time),
        "end_time": _ts_str(tz.end_time),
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


def _build_score_breakdown(score: int, structure: dict) -> dict:
    equal = structure.get("equal")
    ob = structure.get("order_block")
    divergence = structure.get("divergence")
    stoch_os = structure.get("stochastic_in_over_sell", False)
    stoch_ob = structure.get("stochastic_in_over_buy", False)
    bb50 = structure.get("bb50_entry", False)
    return {
        "total": score,
        "equal_sweep": {
            "active": equal is not None,
            "points": 35 if equal is not None else 0,
            "level": _serialize_equal_level(equal),
        },
        "order_block": {
            "active": ob is not None,
            "points": 25 if ob is not None else 0,
            "detail": _serialize_order_block(ob),
        },
        "stoch_divergence": {
            "active": divergence is not None,
            "points": 20 if divergence is not None else 0,
            "direction": _enum_val(divergence),
        },
        "stoch_oversold": {
            "active": stoch_os,
            "points": 15 if stoch_os else 0,
        },
        "stoch_overbought": {
            "active": stoch_ob,
            "points": 15 if stoch_ob else 0,
        },
        "bb50_entry": {
            "active": bb50,
            "points": 15 if bb50 else 0,
        },
    }


def _build_market_structure(context: StrategyContext) -> dict:
    fractal = context.fractal
    return {
        "trend": _enum_val(context.trend) if hasattr(context, "trend") else None,
        "fractal": {
            "high": fractal.high,
            "low": fractal.low,
            "trend": _enum_val(fractal.trend),
            "start_date": _ts_str(fractal.start_date),
        } if fractal else None,
        "atr": context.atr,
        "annual_high": context.annual_high,
        "annual_low": context.annual_low,
        "semester_high": context.semester_high,
        "semester_low": context.semester_low,
        "order_blocks": [_serialize_order_block(ob) for ob in (context.order_blocks or [])],
        "equal_highs": [_serialize_equal_level(el) for el in (context.equal_highs or [])],
        "equal_lows": [_serialize_equal_level(el) for el in (context.equal_lows or [])],
        "bos": [_serialize_structure_event(e) for e in (context.bos or [])],
        "choch": [_serialize_structure_event(e) for e in (context.choch or [])],
        "fair_value_gaps": [_serialize_fvg(fvg) for fvg in (context.fair_value_gaps or [])],
        "trend_zones": [_serialize_trend_zone(tz) for tz in (context.trend_zones or [])],
    }


class TradeJournal:
    def __init__(self, symbol: str, log_dir: str = "logs"):
        self.symbol = symbol
        os.makedirs(log_dir, exist_ok=True)
        self.path = os.path.join(log_dir, f"{symbol}_journal.json")

    def _load(self) -> dict:
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        return {"symbol": self.symbol, "trades": []}

    def _save(self, data: dict) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)

    def _find_trade(self, data: dict, exchange_order_id: str) -> dict | None:
        for trade in data["trades"]:
            if trade.get("trade_id") == exchange_order_id:
                return trade
        return None

    def log_entry_placed(
        self,
        entry: Entry,
        slot: str,
        candle: Candle,
        score: int,
        structure: dict,
        context: StrategyContext,
    ) -> None:
        data = self._load()
        now = _ts()
        trade = {
            "trade_id": entry.exchange_order_id or entry.client_order_id or f"{slot}_{now}",
            "entry_slot": slot,
            "side": _enum_val(entry.side),
            "status": "WAITING",
            "signal": {
                "datetime": now,
                "candle_4h": _serialize_candle(candle),
                "score": score,
                "score_breakdown": _build_score_breakdown(score, structure),
                "market_structure": _build_market_structure(context),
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
        data["trades"].append(trade)
        self._save(data)

    def log_entry_filled(
        self,
        entry: Entry,
        fill_price: float,
        tp_price: float,
        sl_price: float,
        ts: datetime,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        now = _ts_str(ts) or _ts()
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
            "datetime": _ts(),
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
        ts: datetime,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        now = _ts_str(ts) or _ts()
        trade["status"] = "TAKED"
        trade["result"] = {
            "outcome": "TP",
            "exit_price": exit_price,
            "datetime": now,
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
        ts: datetime,
    ) -> None:
        data = self._load()
        trade = self._find_trade(data, entry.exchange_order_id or entry.client_order_id)
        if trade is None:
            return
        now = _ts_str(ts) or _ts()
        trade["status"] = "STOP_LOSS_BROKEN"
        trade["result"] = {
            "outcome": "SL",
            "exit_price": exit_price,
            "datetime": now,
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
