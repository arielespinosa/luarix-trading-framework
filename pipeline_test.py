"""
Pipeline Backtest
=================
Toma velas 4h reales de un broker, itera una a una llamando al pipeline real
(luis_strategy -> luis_strategy_4h_operative). Simula fills, TP/SL y P&L.
No ejecuta nada en la exchange.

Uso:
    python pipeline_test.py

Requiere API keys configuradas en .env para Binance o Bitunix.
"""

import csv
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional

import pandas as pd

from app.brokers.factory import AvailableBrokers, BrokerFactory
from app.brokers.market_data.provider import DataFormat
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Trend
from config import settings


SYMBOL = settings.PIPELINE_SYMBOL
INTERVAL = "1d"
INITIAL_CAPITAL = 1000.0
YEAR = datetime.now().year
LOG_DIR = "logs"
EVENTS_LOG = os.path.join(LOG_DIR, "backtest_events.csv")
SUMMARY_LOG = os.path.join(LOG_DIR, "backtest_summary.txt")
os.makedirs(LOG_DIR, exist_ok=True)

# ── Modelos de simulación ────────────────────────────────
@dataclass
class PendingOrder:
    label: str
    side: Side
    limit_price: float
    quantity: float
    filled: bool = False
    fill_price: float = 0.0

@dataclass
class Position:
    entry: PendingOrder
    tp_price: float
    sl_price: float
    tp_hit: bool = False
    sl_hit: bool = False
    close_price: float = 0.0
    pnl: float = 0.0

@dataclass
class BState:
    capital: float = INITIAL_CAPITAL
    peak: float = INITIAL_CAPITAL
    orders: List[PendingOrder] = field(default_factory=list)
    positions: List[Position] = field(default_factory=list)
    trades: List[Position] = field(default_factory=list)
    n_entries: int = 0
    n_fills: int = 0
    n_tp: int = 0
    n_sl: int = 0

sim = BState()

# ── Logger CSV ───────────────────────────────────────────
HEADERS = ["time","event","side","price","qty","label","tp","sl","capital","detail"]

def log(event, candle_time, side="", price=0, qty=0, label="", tp=0, sl=0, detail=""):
    exists = os.path.isfile(EVENTS_LOG)
    row = {"time":candle_time.isoformat(),"event":event,"side":side,
           "price":round(price,2),"qty":round(qty,6),"label":label,
           "tp":round(tp,2),"sl":round(sl,2),"capital":round(sim.capital,2),"detail":detail}
    with open(EVENTS_LOG,"a",newline="",encoding="utf-8") as f:
        w = csv.DictWriter(f,fieldnames=HEADERS)
        if not exists: w.writeheader()
        w.writerow(row)
    t = candle_time.strftime("%m-%d %H:%M")
    print(f"[{t}] {event:25s} cap={sim.capital:>8.2f}" + (f" | {detail}" if detail else ""))

# ── SimBroker ────────────────────────────────────────────
class CachedProvider:
    """Wrapper que añade caché al provider real (evita llamadas repetidas a Bitunix)."""
    def __init__(self, inner):
        self._inner = inner
        self._cache = {}
    def __getattr__(self, name):
        return getattr(self._inner, name)
    def get_historical_candles(self, symbol, interval=None, **kw):
        key = (symbol, interval)
        if key not in self._cache:
            self._cache[key] = self._inner.get_historical_candles(symbol, interval, **kw)
        return self._cache[key]

class SimBroker:
    def __init__(self, provider):
        self.market_data_provider = CachedProvider(provider)
        self.orders = []
        self.ocos = []
    def get_historical_candles(self, *a, **kw):
        return self.market_data_provider.get_historical_candles(*a, **kw)
    def get_last_candles(self, *a, **kw):
        return self.market_data_provider.get_last_candles(*a, **kw)
    def place_order(self, req):
        sim.n_entries += 1
        side = "BUY" if req.side==Side.BUY else "SELL"
        label = f"entry_{sim.n_entries}"
        po = PendingOrder(label=label,side=req.side,limit_price=req.price,quantity=req.quantity)
        sim.orders.append(po)
        ack = OrderAck(client_order_id=req.client_order_id or f"sim-{sim.n_entries}",
                       symbol=req.symbol or SYMBOL, side=req.side,
                       status=OrderStatus.NEW, exchange_order_id=100000+sim.n_entries)
        return ack, []
    def place_oco_order(self, symbol=None, side=None, quantity=None,
                        take_profit_price=None, stop_price=None, stop_limit_price=None, **kw):
        tp_ack = OrderAck(client_order_id="oco-tp",symbol=symbol or SYMBOL,
                          side=side,status=OrderStatus.NEW,exchange_order_id=200000)
        sl_ack = OrderAck(client_order_id="oco-sl",symbol=symbol or SYMBOL,
                          side=side,status=OrderStatus.NEW,exchange_order_id=300000)
        return tp_ack, sl_ack
    def cancel_order(self, symbol=None, order_id=None):
        sim.orders = [o for o in sim.orders if o.filled]

# ── Lógica de fills ─────────────────────────────────────
def check_fills(c_open, c_high, c_low, c_time):
    for po in list(sim.orders):
        if po.filled: continue
        filled, fp = False, 0.0
        if po.side == Side.BUY and c_low <= po.limit_price:
            filled, fp = True, min(po.limit_price, c_open)
        elif po.side == Side.SELL and c_high >= po.limit_price:
            filled, fp = True, max(po.limit_price, c_open)
        if not filled: continue
        po.filled = True
        po.fill_price = fp
        sim.n_fills += 1
        s = "BUY" if po.side==Side.BUY else "SELL"
        log("FILL", c_time, s, fp, po.quantity*po.fill_price, po.label,
            detail=f"price={po.limit_price:.2f}")

        # Asignar TP/SL
        import pipeline as P
        ctx = P.context
        tp = (ctx.entry_first_30.tp_price if ctx and ctx.entry_first_30 else fp*1.02)
        sl = (ctx.entry_first_30.sl_price if ctx and ctx.entry_first_30 else fp*0.90)
        pos = Position(entry=po, tp_price=tp, sl_price=sl)
        sim.positions.append(pos)
        log("TP_SL_SET", c_time, s, fp, po.quantity*fp, po.label, tp, sl)

    sim.orders = [o for o in sim.orders if not o.filled]

def check_tp_sl(c_high, c_low, c_time):
    for pos in list(sim.positions):
        if pos.tp_hit or pos.sl_hit: continue
        s = "BUY" if pos.entry.side==Side.BUY else "SELL"
        hit, ev = False, ""
        if pos.entry.side == Side.BUY:
            if c_high >= pos.tp_price:   hit, ev = True, "TP"
            elif c_low <= pos.sl_price:  hit, ev = True, "SL"
        else:
            if c_low <= pos.tp_price:    hit, ev = True, "TP"
            elif c_high >= pos.sl_price: hit, ev = True, "SL"
        if not hit: continue
        pos.tp_hit = ev == "TP"
        pos.sl_hit = ev == "SL"
        pos.close_price = pos.tp_price if pos.tp_hit else pos.sl_price
        if pos.entry.side == Side.BUY:
            pos.pnl = (pos.close_price - pos.entry.fill_price) * pos.entry.quantity
        else:
            pos.pnl = (pos.entry.fill_price - pos.close_price) * pos.entry.quantity
        sim.capital += pos.entry.quantity * pos.entry.fill_price + pos.pnl
        sim.trades.append(pos)
        sim.positions.remove(pos)
        if pos.tp_hit: sim.n_tp += 1
        if pos.sl_hit: sim.n_sl += 1
        log(ev, c_time, s, pos.close_price, pos.entry.quantity*pos.entry.fill_price,
            pos.entry.label, detail=f"pnl={pos.pnl:+.2f}")
    mv = sum(p.entry.quantity * p.entry.fill_price for p in sim.positions)
    eq = sim.capital + mv
    if eq > sim.peak: sim.peak = eq

def in_position():
    return bool(sim.orders) or bool(sim.positions)

# ── Kline msg ────────────────────────────────────────────
def kline_msg(date, o, h, l, c, v):
    ts = int(date.timestamp() * 1000)
    return {"k": {"t":ts,"T":ts+3_600_000*4-1,"s":SYMBOL,"i":INTERVAL,
                  "f":0,"L":0,"o":str(o),"c":str(c),"h":str(h),"l":str(l),
                  "v":str(v),"n":0,"x":True,"q":"0","V":"0","Q":"0","B":"0"}}

# ── Obtener broker para market data ─────────────────────
def get_data_provider():
    brokers = [
        (AvailableBrokers.BITUNIX, False, "Bitunix"),
        (AvailableBrokers.BITUNIX, True, "Bitunix testnet"),
        (AvailableBrokers.BINANCE, False, "Binance"),
    ]
    for name, testnet, label in brokers:
        try:
            b = BrokerFactory.get_broker(name, testnet=testnet, test_order=True)
            p = b.market_data_provider
            # probar conexión
            _ = p.get_last_price(SYMBOL)
            print(f"Conectado a {label}")
            return p
        except Exception as e:
            print(f"  {label}: {e}")
    print("ERROR: No se pudo conectar a ningún broker. Revisa tus API keys en .env")
    sys.exit(1)

# ── Main ─────────────────────────────────────────────────
def main():
    print(f"\n{'='*60}")
    print(f"  Pipeline Backtest — {SYMBOL} {INTERVAL}")
    print(f"  Capital inicial: ${INITIAL_CAPITAL:.2f}")
    print(f"{'='*60}\n")

    # 1. Conectar broker
    provider = get_data_provider()

    # 2. Cargar datos 4h
    print(f"\nCargando {INTERVAL} último año...")
    df = provider.get_historical_candles(
        SYMBOL, start=datetime(YEAR-1,1,1), end=datetime.now(),
        interval=INTERVAL, format=DataFormat.OHLCV)
    if "date" not in df.columns:
        print(f"ERROR: columnas={list(df.columns)}")
        sys.exit(1)
    df = df.sort_values("date").reset_index(drop=True)
    print(f"  {len(df)} velas ({df['date'].iloc[0].date()} -> {df['date'].iloc[-1].date()})")

    # 3. Override pipeline
    import pipeline as P
    P.broker = SimBroker(provider)
    P.context = P.StrategyContext(start=df["date"].iloc[0])
    P.candle_df = pd.DataFrame()
    P.daily_candle_df = None

    # 4. Iniciar estrategia
    fractal = Fractal(
        high=float(df["high"].max()*1.1),
        low=float(df["low"].min()*0.9),
        trend=Trend.BULLISH,
        start_date=df["date"].iloc[0],
    )
    P.luis_strategy(fractal)
    ctx = P.context
    print(f"\nEstrategia: trend={ctx.trend.name}  "
          f"anual={ctx.annual_high:.0f}/{ctx.annual_low:.0f}")
    print(f"  OB={len(ctx.order_blocks)}  BOS={len(ctx.bos)}  CHoCH={len(ctx.choch)}")
    print(f"  EQH={len(ctx.equal_highs)}  EQL={len(ctx.equal_lows)}")

    # 5. Iterar velas
    total = len(df)
    scores = []
    for idx, row in df.iterrows():
        r = {k: float(row[k]) for k in ["open","high","low","close","volume"]}
        c_time = row["date"]

        # Simular fills y TP/SL primero
        check_fills(r["open"], r["high"], r["low"], c_time)
        check_tp_sl(r["high"], r["low"], c_time)

        # Llamar pipeline
        msg = kline_msg(c_time, r["open"], r["high"], r["low"], r["close"], r["volume"])
        P.luis_strategy_4h_operative(msg)

        # Score info (ammount_of_entries > 0 significa que se superó el umbral)
        sc = P.context.ammount_of_entries
        scores.append(sc)

        if (idx+1) % 50 == 0 or (idx+1) == total:
            npos = len(sim.positions)
            print(f"  [{idx+1}/{total}] entries={sc} orders={len(sim.orders)} "
                  f"pos={npos} capital={sim.capital:.2f}")

    # 6. Score stats
    max_score = max(scores) if scores else 0
    scored_entries = sum(1 for s in scores if s > 0)

    # 7. Resumen
    pnl = sim.capital - INITIAL_CAPITAL
    roi = pnl/INITIAL_CAPITAL*100
    wr = sim.n_tp/max(sim.n_tp+sim.n_sl,1)*100
    print(f"\n{'='*60}")
    print(f"  BACKTEST COMPLETADO")
    print(f"{'='*60}")
    print(f"  Velas:          {total}")
    print(f"  Velas con score: {scored_entries}/{total}")
    print(f"  Entradas:       {sim.n_entries}")
    print(f"  Fills:          {sim.n_fills}")
    print(f"  TP/SL:          {sim.n_tp}W / {sim.n_sl}L  (win rate {wr:.1f}%)")
    print(f"  Capital:        ${INITIAL_CAPITAL:.2f} -> ${sim.capital:.2f}")
    print(f"  PnL:            ${pnl:+.2f} ({roi:+.2f}%)")
    print(f"  Peak equity:    ${sim.peak:.2f}")

    with open(SUMMARY_LOG,"w") as f:
        f.write(f"Backtest {SYMBOL} {INTERVAL}\n")
        f.write(f"Velas:{total}  Entradas:{sim.n_entries}  Fills:{sim.n_fills}\n")
        f.write(f"TP:{sim.n_tp}  SL:{sim.n_sl}  WR:{wr:.1f}%\n")
        f.write(f"Capital:${INITIAL_CAPITAL:.2f}->${sim.capital:.2f}  PnL:{pnl:+.2f}({roi:+.2f}%)\n")
    print(f"\nResumen: {SUMMARY_LOG}")
    print(f"Eventos: {EVENTS_LOG}")

if __name__ == "__main__":
    main()
