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
INTERVAL = "4h"
INITIAL_CAPITAL = 1000.0
YEAR = datetime.now().year
LOG_DIR = "logs"
EVENTS_LOG = os.path.join(LOG_DIR, "backtest_events.csv")
SUMMARY_LOG = os.path.join(LOG_DIR, "backtest_summary.txt")
os.makedirs(LOG_DIR, exist_ok=True)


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


class SimBroker:
    def __init__(self, provider):
        self.market_data_provider = provider
        self.orders = []
        self.ocos = []
    
    def get_historical_candles(self, *a, **kw):
        return self.market_data_provider.get_historical_candles(*a, **kw)
    
    def get_last_candles(self, *a, **kw):
        return self.market_data_provider.get_last_candles(*a, **kw)
    
    def place_order(self, req):
        pass
    
    def place_oco_order(self, symbol=None, side=None, quantity=None, take_profit_price=None, stop_price=None, stop_limit_price=None, **kw):
        pass

    def cancel_order(self, symbol=None, order_id=None):
        pass

# ── Obtener broker para market data ─────────────────────
def get_data_provider():
    brokers = [
        (AvailableBrokers.BITUNIX, True, "Bitunix"),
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
    print(f"\nEstrategia: trend={P.context.trend.name}  "
          f"anual={P.context.annual_high:.0f}/{P.context.annual_low:.0f}  "
          f"OB={len(P.context.order_blocks)}  "
          f"EQ={len(P.context.equal_highs)+len(P.context.equal_lows)}")

    # 5. Iterar velas
    total = len(df)
    for idx, row in df.iterrows():
        r = {k: float(row[k]) for k in ["open","high","low","close","volume"]}
        c_time = row["date"]

        # Simular fills y TP/SL primero
        check_fills(r["open"], r["high"], r["low"], c_time)
        check_tp_sl(r["high"], r["low"], c_time)

        # Llamar pipeline
        msg = kline_msg(c_time, r["open"], r["high"], r["low"], r["close"], r["volume"])
        P.luis_strategy_4h_operative(msg)

        if (idx+1) % 500 == 0:
            print(f"  [{idx+1}/{total}] orders={len(sim.orders)} "
                  f"pos={len(sim.positions)} capital={sim.capital:.2f}")

    # 6. Resumen
    pnl = sim.capital - INITIAL_CAPITAL
    roi = pnl/INITIAL_CAPITAL*100
    wr = sim.n_tp/max(sim.n_tp+sim.n_sl,1)*100
    print(f"\n{'='*60}")
    print(f"  BACKTEST COMPLETADO")
    print(f"{'='*60}")
    print(f"  Velas:       {total}")
    print(f"  Entradas:    {sim.n_entries}")
    print(f"  Fills:       {sim.n_fills}")
    print(f"  TP/SL:       {sim.n_tp}W / {sim.n_sl}L  (win rate {wr:.1f}%)")
    print(f"  Capital:     ${INITIAL_CAPITAL:.2f} -> ${sim.capital:.2f}")
    print(f"  PnL:         ${pnl:+.2f} ({roi:+.2f}%)")
    print(f"  Peak equity: ${sim.peak:.2f}")

    with open(SUMMARY_LOG,"w") as f:
        f.write(f"Backtest {SYMBOL} {INTERVAL}\n")
        f.write(f"Velas:{total}  Entradas:{sim.n_entries}  Fills:{sim.n_fills}\n")
        f.write(f"TP:{sim.n_tp}  SL:{sim.n_sl}  WR:{wr:.1f}%\n")
        f.write(f"Capital:${INITIAL_CAPITAL:.2f}->${sim.capital:.2f}  PnL:{pnl:+.2f}({roi:+.2f}%)\n")
    print(f"\nResumen: {SUMMARY_LOG}")
    print(f"Eventos: {EVENTS_LOG}")

if __name__ == "__main__":
    main()
