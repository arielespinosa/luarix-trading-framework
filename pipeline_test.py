"""
Pipeline Backtest
=================
Simula el bot: itera velas CSV y llama a los métodos reales del pipeline.
NO calcula TP/SL — eso lo hace la estrategia.
Solo simula el exchange: place_order, place_oco_order, fills, TP/SL.

Uso: python pipeline_test.py
"""

import os, sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import List

import pandas as pd

from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Trend
from config import settings

SYMBOL = settings.PIPELINE_SYMBOL
INTERVAL = "1d"
INITIAL_CAPITAL = 1000.0
LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)
CSV_PATH = "marketdata/BTCUSDT_1d.csv"


# ── Estado del backtest ──
@dataclass
class PendingOrder:
    label: str; side: Side; limit_price: float; quantity: float
    filled: bool = False; fill_price: float = 0.0

@dataclass
class Position:
    po: PendingOrder; tp_price: float; sl_price: float
    tp_hit: bool = False; sl_hit: bool = False
    close_price: float = 0.0; pnl: float = 0.0

@dataclass
class BState:
    capital: float = INITIAL_CAPITAL; peak: float = INITIAL_CAPITAL
    orders: List[PendingOrder] = field(default_factory=list)
    positions: List[Position] = field(default_factory=list)
    n_entries: int = 0; n_fills: int = 0; n_tp: int = 0; n_sl: int = 0

sim = BState()


# ── CsvProvider: MarketDataProvider con datos locales ──
class CsvProvider(MarketDataProvider):
    def __init__(self, df: pd.DataFrame): self._df = df
    def get_historical_candles(self, symbol, interval, start=None, end=None,
                                limit=None, format=DataFormat.OHLCV):
        df = self._df
        if start: df = df[df["date"] >= start]
        if end:   df = df[df["date"] <= end]
        if format == DataFormat.OHLCV:
            return df[["date","open","high","low","close","volume"]].copy()
        return [Candle(symbol, interval, open_time=r["date"], open=r["open"],
                high=r["high"], low=r["low"], close=r["close"],
                volume=r["volume"], is_closed=True) for _, r in df.iterrows()]
    def get_last_candles(self,s,i,l): return self.get_historical_candles(s,i,format=DataFormat.CANDLE)[:l]
    def get_last_price(self,s): return float(self._df["close"].iloc[-1])
    def get_order_book(self,s,l=20): return {"bids":[],"asks":[]}
    def async_get_candles(self,s,i,l): pass


# ── SimBroker: simula el exchange ──
class SimBroker:
    _oco_seq: int = 0
    def __init__(self, df): self.market_data_provider = CsvProvider(df)
    def get_historical_candles(self, *a, **kw): return self.market_data_provider.get_historical_candles(*a,**kw)
    def get_last_candles(self, *a, **kw): return self.market_data_provider.get_last_candles(*a,**kw)

    def place_order(self, req):
        sim.n_entries += 1
        po = PendingOrder(label=f"entry_{sim.n_entries}", side=req.side,
                          limit_price=req.price, quantity=req.quantity)
        sim.orders.append(po)
        return OrderAck(client_order_id=req.client_order_id or f"sim-{sim.n_entries}",
                        symbol=req.symbol or SYMBOL, side=req.side,
                        status=OrderStatus.NEW, exchange_order_id=100000+sim.n_entries), []

    def place_oco_order(self, symbol=None, side=None, quantity=None,
                        take_profit_price=None, stop_price=None,
                        stop_limit_price=None, **kw):
        self._oco_seq += 1
        return (self._oco_seq,
                OrderAck(client_order_id=f"oco-tp-{self._oco_seq}", symbol=symbol or SYMBOL,
                         side=side, status=OrderStatus.NEW, exchange_order_id=200000+self._oco_seq),
                OrderAck(client_order_id=f"oco-sl-{self._oco_seq}", symbol=symbol or SYMBOL,
                         side=side, status=OrderStatus.NEW, exchange_order_id=300000+self._oco_seq))

    def cancel_order(self, symbol=None, order_id=None):
        sim.orders = [o for o in sim.orders if o.filled]


# ── Helpers ──
def kline_msg(date, o, h, l, c, v):
    ts = int(date.timestamp()*1000)
    return {"k":{"t":ts,"T":ts+86_400_000-1,"s":SYMBOL,"i":INTERVAL,
                 "f":0,"L":0,"o":str(o),"c":str(c),"h":str(h),"l":str(l),
                 "v":str(v),"n":0,"x":True,"q":"0","V":"0","Q":"0","B":"0"}}

def load_csv():
    df = pd.read_csv(CSV_PATH, parse_dates=["date"]).sort_values("date").reset_index(drop=True)
    df.columns = [c.lower() for c in df.columns]
    print(f"Cargado {CSV_PATH}: {len(df)} velas ({df['date'].iloc[0].date()} -> {df['date'].iloc[-1].date()})")
    return df

def find_entry(ctx, label):
    return {"entry_1": ctx.entry_first_30, "entry_2": ctx.entry_40, "entry_3": ctx.entry_last_30}.get(label)


# ── Main ──
def main():
    df = load_csv()
    total = len(df)
    print(f"\n{'='*60}\n  Pipeline Backtest — {SYMBOL} {INTERVAL}\n  Capital: ${INITIAL_CAPITAL:.2f}\n{'='*60}")

    import pipeline as P
    P.broker = SimBroker(df)
    P.context = P.StrategyContext(start=df["date"].iloc[0])
    P.candle_df = pd.DataFrame()
    P.daily_candle_df = None
    P.feed = None

    fractal = Fractal(high=float(df["high"].max()*1.1), low=float(df["low"].min()*0.9),
                      trend=Trend.BULLISH, start_date=df["date"].iloc[0])
    P.strategy(fractal)

    for idx, row in df.iterrows():
        o,h,l,c,v = [float(row[k]) for k in ["open","high","low","close","volume"]]
        ct = row["date"]

        # 1. Simular fills de órdenes pendientes
        for po in list(sim.orders):
            if po.filled: continue
            if po.side == Side.BUY and l <= po.limit_price:
                po.filled, po.fill_price = True, min(po.limit_price, o)
            elif po.side == Side.SELL and h >= po.limit_price:
                po.filled, po.fill_price = True, max(po.limit_price, o)
            else: continue
            sim.n_fills += 1
            entry = find_entry(P.context, po.label)
            if entry:
                P.on_order_status_change({
                    "X":"FILLED","c":entry.client_order_id or "",
                    "i":entry.exchange_order_id or 0,"g":0})
                sim.capital -= po.quantity * po.fill_price
                sim.positions.append(Position(po=po, tp_price=entry.tp_price or 0,
                                              sl_price=entry.sl_price or 0))
        sim.orders = [o for o in sim.orders if not o.filled]

        # 2. Simular TP/SL
        for pos in list(sim.positions):
            if pos.tp_hit or pos.sl_hit: continue
            side = pos.po.side
            tp_hit = (side == Side.BUY and h >= pos.tp_price) or (side == Side.SELL and l <= pos.tp_price)
            sl_hit = not tp_hit and ((side == Side.BUY and l <= pos.sl_price) or (side == Side.SELL and h >= pos.sl_price))
            if not (tp_hit or sl_hit): continue
            pos.tp_hit, pos.sl_hit = tp_hit, sl_hit
            pos.close_price = pos.tp_price if tp_hit else pos.sl_price
            pos.pnl = ((pos.close_price - pos.po.fill_price) if side==Side.BUY
                      else (pos.po.fill_price - pos.close_price)) * pos.po.quantity
            entry = find_entry(P.context, pos.po.label)
            if entry and entry.oco_list_id:
                P.on_order_status_change({
                    "X":"FILLED",
                    "c":f"oco-tp-{entry.oco_list_id}" if tp_hit else f"oco-sl-{entry.oco_list_id}",
                    "i":entry.oco_tp_order_id if tp_hit else entry.oco_sl_order_id,
                    "g":entry.oco_list_id})
            sim.capital += pos.po.quantity * pos.po.fill_price + pos.pnl
            sim.positions.remove(pos)
            if tp_hit: sim.n_tp += 1
            if sl_hit: sim.n_sl += 1
            eq = sim.capital + sum(p.po.quantity*p.po.fill_price for p in sim.positions)
            if eq > sim.peak: sim.peak = eq

        # 3. Llamar al pipeline (simula cierre de vela 4h)
        P.on_4h_kline(kline_msg(ct, o, h, l, c, v))

        if (idx+1) % 500 == 0 or (idx+1) == total:
            print(f"  [{idx+1}/{total}] entries={P.context.amount_of_entries} "
                  f"orders={len(sim.orders)} pos={len(sim.positions)} cap={sim.capital:.2f}")

    pnl = sim.capital - INITIAL_CAPITAL
    wr = sim.n_tp / max(sim.n_tp+sim.n_sl, 1) * 100
    print(f"\n{'='*60}\n  COMPLETADO\n{'='*60}")
    print(f"  Velas: {total}  Entradas: {sim.n_entries}  Fills: {sim.n_fills}")
    print(f"  TP: {sim.n_tp}W / {sim.n_sl}L  (win rate {wr:.1f}%)")
    print(f"  Capital: ${INITIAL_CAPITAL:.2f} -> ${sim.capital:.2f}  PnL: ${pnl:+.2f} ({pnl/INITIAL_CAPITAL*100:+.2f}%)")
    print(f"  Peak: ${sim.peak:.2f}")

if __name__ == "__main__":
    main()
