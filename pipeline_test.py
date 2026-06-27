"""
Pipeline Backtest
=================
Simula el bot sin exchange real usando velas diarias de un CSV.
Itera velas, ejecuta la lógica real del pipeline (score, entries, TP/SL)
y contabiliza resultados. NO interactúa con la exchange.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import List

import pandas as pd

from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle, Fractal
from app.core.models.orders import OrderAck, OrderStatus
from app.core.models.signals import Side
from app.tradingview.types import Direction, Trend, TrendZone
from config import settings

SYMBOL = settings.PIPELINE_SYMBOL
INITIAL_CAPITAL = 1000.0
CSV_PATH = "marketdata/BTCUSDT_1d.csv"
BACKTEST_START = "2025-01-01"  # fecha inicio de la simulacion (medicion)
# Las velas anteriores a esta fecha se usan como contexto para IPDA


# ── Estado del backtest ──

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
    po: PendingOrder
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
    n_entries: int = 0
    n_fills: int = 0
    n_tp: int = 0
    n_sl: int = 0
    last_entry_idx: int = -1  # indice de la ultima vez que se crearon entradas
    stale_limit: int = 30     # velas sin novedad antes de cancelar pendientes


sim = BState()


# ── CsvProvider: MarketDataProvider con datos locales ──

class CsvProvider(MarketDataProvider):
    def __init__(self, df: pd.DataFrame):
        self._full_df = df
        self._last_visible_idx = None  # None = todo el df

    def _visible_df(self):
        if self._last_visible_idx is None:
            return self._full_df
        return self._full_df.iloc[: self._last_visible_idx + 1]

    def set_visible_up_to(self, idx):
        """Solo expone datos hasta el indice idx (inclusive)."""
        self._last_visible_idx = idx

    def get_historical_candles(self, symbol, interval, start=None, end=None,
                               limit=None, format=DataFormat.OHLCV):
        df = self._visible_df()
        if start:
            df = df[df["date"] >= start]
        if end:
            df = df[df["date"] <= end]
        if limit:
            df = df.iloc[-limit:]
        if format == DataFormat.OHLCV:
            return df[["date", "open", "high", "low", "close", "volume"]].copy()
        return [
            Candle(symbol, interval, open_time=r["date"], open=r["open"],
                   high=r["high"], low=r["low"], close=r["close"],
                   volume=r["volume"], is_closed=True)
            for _, r in df.iterrows()
        ]

    def get_last_candles(self, s, i, l):
        return self.get_historical_candles(s, i, limit=l, format=DataFormat.CANDLE)

    def get_last_price(self, s):
        return float(self._visible_df()["close"].iloc[-1])

    def get_order_book(self, s, l=20):
        return {"bids": [], "asks": []}

    def async_get_candles(self, s, i, l):
        pass


# ── SimBroker: simula el exchange ──

class SimBroker:
    _oco_seq: int = 0

    def __init__(self, df):
        self.market_data_provider = CsvProvider(df)

    def get_historical_candles(self, *a, **kw):
        return self.market_data_provider.get_historical_candles(*a, **kw)

    def get_last_candles(self, *a, **kw):
        return self.market_data_provider.get_last_candles(*a, **kw)

    def place_order(self, req):
        sim.n_entries += 1
        po = PendingOrder(
            label=f"entry_{sim.n_entries}",
            side=req.side,
            limit_price=req.price,
            quantity=req.quantity,
        )
        sim.orders.append(po)
        return (
            OrderAck(
                client_order_id=req.client_order_id or f"sim-{sim.n_entries}",
                symbol=req.symbol or SYMBOL,
                side=req.side,
                status=OrderStatus.NEW,
                exchange_order_id=100000 + sim.n_entries,
            ),
            [],
        )

    def place_oco_order(self, symbol=None, side=None, quantity=None,
                        take_profit_price=None, stop_price=None,
                        stop_limit_price=None, **kw):
        self._oco_seq += 1
        return (
            self._oco_seq,
            OrderAck(client_order_id=f"oco-tp-{self._oco_seq}", symbol=symbol or SYMBOL,
                     side=side, status=OrderStatus.NEW, exchange_order_id=200000 + self._oco_seq),
            OrderAck(client_order_id=f"oco-sl-{self._oco_seq}", symbol=symbol or SYMBOL,
                     side=side, status=OrderStatus.NEW, exchange_order_id=300000 + self._oco_seq),
        )

    def cancel_order(self, symbol=None, order_id=None):
        sim.orders = [o for o in sim.orders if o.filled]

    def update_oco(self, entry=None, new_tp=None, new_sl=None, new_sl_limit=None):
        self._oco_seq += 1
        return (
            self._oco_seq,
            OrderAck(client_order_id=f"oco-tp-{self._oco_seq}", symbol=entry.symbol if entry else SYMBOL,
                     side=Side.SELL, status=OrderStatus.NEW, exchange_order_id=200000 + self._oco_seq),
            OrderAck(client_order_id=f"oco-sl-{self._oco_seq}", symbol=entry.symbol if entry else SYMBOL,
                     side=Side.SELL, status=OrderStatus.NEW, exchange_order_id=300000 + self._oco_seq),
        )


# ── Helpers ──

def kline_msg(date, o, h, l, c, v):
    ts = int(date.timestamp() * 1000)
    return {
        "k": {
            "t": ts, "T": ts + 86_400_000 - 1, "s": SYMBOL, "i": "1d",
            "f": 0, "L": 0, "o": str(o), "c": str(c), "h": str(h), "l": str(l),
            "v": str(v), "n": 0, "x": True, "q": "0", "V": "0", "Q": "0", "B": "0",
        }
    }


def load_csv():
    df = pd.read_csv(CSV_PATH, parse_dates=["date"]).sort_values("date").reset_index(drop=True)
    df.columns = [c.lower() for c in df.columns]
    print(f"Cargado {CSV_PATH}: {len(df)} velas ({df['date'].iloc[0].date()} -> {df['date'].iloc[-1].date()})")
    return df


def find_entry(ctx, po):
    """Busca la Entry en el context por precio + cantidad (evita dependencia de labels)."""
    for attr in ["entry_first_30", "entry_40", "entry_last_30"]:
        entry = getattr(ctx, attr, None)
        if entry and entry.price == po.limit_price and entry.quantity == po.quantity:
            return entry
    return None


# ── Main ──

def main():
    df = load_csv()
    total = len(df)

    # Indice desde donde empezar la simulacion
    start_idx = df[df["date"] >= BACKTEST_START].index[0]
    n_history = int(start_idx)  # velas previas como contexto IPDA
    n_run = total - int(start_idx)
    print(f"\n{'=' * 60}")
    print(f"  Pipeline Backtest -- {SYMBOL} 1d")
    print(f"  Contexto IPDA: {n_history} velas ({df['date'].iloc[0].date()} -> {df['date'].iloc[start_idx-1].date()})")
    print(f"  Simulacion:    {n_run} velas ({df['date'].iloc[start_idx].date()} -> {df['date'].iloc[-1].date()})")
    print(f"  Capital inicial: ${INITIAL_CAPITAL:.2f}")
    print(f"{'=' * 60}\n")

    import pipeline as P
    from strategy import initialize_ipda_target_elements, calc_stop_loss, calc_take_proffit

    P.broker = SimBroker(df)
    P.context = P.StrategyContext(start=df["date"].iloc[0])
    P.candle_df = df.iloc[:start_idx].copy()
    P.feed = None

    fractal = Fractal(
        high=float(df["high"].max() * 1.1),
        low=float(df["low"].min() * 0.9),
        trend=Trend.BULLISH,
        start_date=df["date"].iloc[0],
    )
    P.context.fractal = fractal

    # IPDA con todo el contexto histórico disponible (hasta start_idx)
    P.context.daily_candle_df = df.iloc[:start_idx].copy()
    initialize_ipda_target_elements(P.context)

    # Forzar tendencia BULLISH
    if P.context.trend_zones:
        last = P.context.trend_zones[-1]
        P.context.trend_zones[-1] = TrendZone(
            start_index=last.start_index, end_index=last.end_index,
            direction=Direction.BULLISH
        )

    for idx in range(int(start_idx), total):
        row = df.iloc[idx]
        o, h, l, c, v = [float(row[k]) for k in ["open", "high", "low", "close", "volume"]]
        ct = row["date"]

        # CsvProvider solo ve datos hasta la vela anterior (sin look-ahead)
        P.broker.market_data_provider.set_visible_up_to(idx - 1)

        # Crecer candle_df para indicadores (stochastic, bb50)
        P.candle_df = pd.concat([P.candle_df, pd.DataFrame([row])], ignore_index=True)

        # ─── 1. Simular fills de órdenes limit pendientes ───
        for po in list(sim.orders):
            if po.filled:
                continue
            if po.side == Side.BUY and l <= po.limit_price:
                po.filled = True
                po.fill_price = min(po.limit_price, o)
            elif po.side == Side.SELL and h >= po.limit_price:
                po.filled = True
                po.fill_price = max(po.limit_price, o)
            else:
                continue

            sim.n_fills += 1
            entry = find_entry(P.context, po)
            if entry:
                stop_price, _ = calc_stop_loss(P.context, entry)
                take_proffit = calc_take_proffit(entry, P.context.daily_candle_df)
                entry.tp_price = take_proffit
                entry.sl_price = stop_price
                entry.status = P.EntryStatus.FILLED

                sim.capital -= po.quantity * po.fill_price
                sim.positions.append(Position(
                    po=po,
                    tp_price=entry.tp_price or 0,
                    sl_price=entry.sl_price or 0,
                ))
                print(f"  [{ct.date()}] FILL {po.label} @{po.fill_price:.2f} "
                      f"qty={po.quantity:.4f}  TP={entry.tp_price:.2f} SL={entry.sl_price:.2f}")

        sim.orders = [o for o in sim.orders if not o.filled]

        # ─── 2. Simular TP/SL ───
        for pos in list(sim.positions):
            if pos.tp_hit or pos.sl_hit:
                continue

            side = pos.po.side
            tp_hit = (side == Side.BUY and h >= pos.tp_price) or (side == Side.SELL and l <= pos.tp_price)
            sl_hit = not tp_hit and (
                (side == Side.BUY and l <= pos.sl_price) or (side == Side.SELL and h >= pos.sl_price)
            )

            if not (tp_hit or sl_hit):
                continue

            pos.tp_hit = tp_hit
            pos.sl_hit = sl_hit
            pos.close_price = pos.tp_price if tp_hit else pos.sl_price
            pos.pnl = (
                (pos.close_price - pos.po.fill_price)
                if side == Side.BUY
                else (pos.po.fill_price - pos.close_price)
            ) * pos.po.quantity

            entry = find_entry(P.context, pos.po)
            if entry:
                entry.status = P.EntryStatus.TAKED if tp_hit else P.EntryStatus.STOP_lOSS_BROKEN
                entry.end = datetime.now()

            sim.capital += pos.po.quantity * pos.po.fill_price + pos.pnl
            sim.positions.remove(pos)

            if tp_hit:
                sim.n_tp += 1
                print(f"  [{ct.date()}] TP HIT {pos.po.label} @{pos.close_price:.2f}  PnL=${pos.pnl:+.2f}")
            if sl_hit:
                sim.n_sl += 1
                print(f"  [{ct.date()}] SL HIT {pos.po.label} @{pos.close_price:.2f}  PnL=${pos.pnl:+.2f}")

            # Reset del ciclo si corresponde
            all_closed = all(
                e.status in (P.EntryStatus.TAKED, P.EntryStatus.STOP_lOSS_BROKEN)
                for e in P.context.entries
            )
            if P.context.amount_taked_entries == 1 or all_closed:
                P.context.cancel_pending_entries(P.broker)
                P.context.reset()

            eq = sim.capital + sum(p.po.quantity * p.po.fill_price for p in sim.positions)
            if eq > sim.peak:
                sim.peak = eq

        # ─── 3. Pipeline: score, entries, IPDA refresh (via on_4h_kline line 80-82) ───
        P.on_4h_kline(kline_msg(ct, o, h, l, c, v))

        # ─── 4. Cleanup de órdenes pendientes estancadas ───
        if P.context.amount_of_entries > 0 and P.context.amount_filled_entries == 0:
            if sim.last_entry_idx == -1:
                sim.last_entry_idx = idx
            if idx - sim.last_entry_idx > sim.stale_limit:
                P.context.cancel_pending_entries(P.broker)
                P.context.reset()
                sim.last_entry_idx = -1
        else:
            sim.last_entry_idx = -1

        # Progreso
        if (idx + 1) % 500 == 0 or (idx + 1) == total:
            print(
                f"  [{idx + 1}/{total}] entries={P.context.amount_of_entries} "
                f"pendings={len(sim.orders)} posiciones={len(sim.positions)} "
                f"capital=${sim.capital:.2f}"
            )

    # ─── Resultados finales ───
    pnl = sim.capital - INITIAL_CAPITAL
    wr = sim.n_tp / max(sim.n_tp + sim.n_sl, 1) * 100
    print(f"\n{'=' * 60}")
    print(f"  COMPLETADO -- {SYMBOL} 1d")
    print(f"{'=' * 60}")
    print(f"  Periodo simulacion: {df['date'].iloc[start_idx].date()} -> {df['date'].iloc[-1].date()}")
    print(f"  Velas procesadas: {n_run}")
    print(f"  Entradas (ordenes limit): {sim.n_entries}")
    print(f"  Fills: {sim.n_fills}")
    print(f"  TP: {sim.n_tp}W / SL: {sim.n_sl}L  (Win Rate: {wr:.1f}%)")
    print(f"  Capital: ${INITIAL_CAPITAL:.2f} -> ${sim.capital:.2f}")
    print(f"  PnL: ${pnl:+.2f}  ({pnl / INITIAL_CAPITAL * 100:+.2f}%)")
    print(f"  Peak equity: ${sim.peak:.2f}")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
