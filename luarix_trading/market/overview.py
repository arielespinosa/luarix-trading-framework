"""El resumen del mercado de un exchange (la API que usa el backend).

    from luarix_exchange.factory import ExchangeFactory
    from luarix_exchange.sources import global_market_source, sentiment_source
    from luarix_trading.market import build_overview

    exchange = ExchangeFactory.exchange_class("binance").public()
    overview = build_overview(exchange, quote="USDT",
                              global_source=global_market_source(),
                              sentiment_source=sentiment_source())

Funciona con CUALQUIER exchange que tenga `TICKER_STATS`; el funding sale
solo si además tiene `FUNDING_RATES`. Lo que falle de las fuentes opcionales
(funding, CoinGecko, Fear & Greed) deja su sección vacía y una línea en
`errors`; sin estadísticas del exchange no hay resumen y la excepción sube.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from statistics import median

from luarix_exchange.capabilities import Capability
from luarix_exchange.models.market import FundingRate, Ticker24h

from luarix_trading.market.models import (
    Breadth,
    FundingExtremes,
    FundingRow,
    MarketOverview,
    MarketPulse,
    Mover,
    SectorPerformance,
)
from luarix_trading.market.screener import is_market_pair, range_pct
from luarix_trading.market.sectors import OTHER, sector_of

logger = logging.getLogger(__name__)

#: Volumen mínimo en 24h (en la moneda cotizada) para entrar en el resumen:
#: por debajo, un par se mueve un 40 % con dos órdenes y no dice nada del mercado.
MIN_UNIVERSE_VOLUME = 100_000.0
#: Para destacar como gainer/loser hace falta más liquidez todavía.
MIN_MOVER_VOLUME = 1_000_000.0
#: Un cambio menor que esto (en %) cuenta como "plano" en la amplitud.
FLAT_THRESHOLD = 0.1
MAJORS = ("BTC", "ETH", "SOL", "BNB", "XRP")
#: Puntos de cada sparkline de 7 días (CoinGecko da 168, uno por hora): de
#: sobra para dibujarla y la respuesta pesa la cuarta parte.
SPARKLINE_POINTS = 42
HOURS_PER_YEAR = 24 * 365


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _mover(ticker: Ticker24h) -> Mover:
    return Mover(
        symbol=ticker.symbol, base=ticker.base, quote=ticker.quote, last=ticker.last,
        change_pct=ticker.change_pct, volume_quote=ticker.volume_quote, sector=sector_of(ticker.base),
    )


def thin(points: Sequence[float], size: int = SPARKLINE_POINTS) -> list[float]:
    """Una serie reducida a ~`size` puntos, conservando el último."""
    if len(points) <= size:
        return list(points)
    step = len(points) / size
    thinned = [points[int(i * step)] for i in range(size - 1)]
    return [*thinned, points[-1]]


def market_universe(tickers: Sequence[Ticker24h], quote: str, min_volume: float = MIN_UNIVERSE_VOLUME) -> list[Ticker24h]:
    """Los pares que cuentan como "el mercado": esa moneda cotizada, sin
    stablecoins ni apalancados, con volumen mínimo."""
    return [
        t for t in tickers
        if t.quote.upper() == quote.upper() and is_market_pair(t) and t.volume_quote >= min_volume
    ]


def breadth_of(universe: Sequence[Ticker24h]) -> Breadth:
    up = sum(1 for t in universe if t.change_pct > FLAT_THRESHOLD)
    down = sum(1 for t in universe if t.change_pct < -FLAT_THRESHOLD)
    return Breadth(advancers=up, decliners=down, unchanged=len(universe) - up - down)


def sectors_of(universe: Sequence[Ticker24h]) -> list[SectorPerformance]:
    """Cambio de cada sector ponderado por volumen (un par grande pesa más que
    diez pequeños), del mejor al peor; "Other" al final."""
    groups: dict[str, list[Ticker24h]] = defaultdict(list)
    for ticker in universe:
        groups[sector_of(ticker.base)].append(ticker)
    result = []
    for sector, members in groups.items():
        volume = sum(t.volume_quote for t in members)
        change = sum(t.change_pct * t.volume_quote for t in members) / volume if volume else 0.0
        liquid = [t for t in members if t.volume_quote >= MIN_MOVER_VOLUME] or members
        leader = max(liquid, key=lambda t: t.change_pct)
        result.append(SectorPerformance(sector, change, volume, len(members), _mover(leader)))
    return sorted(result, key=lambda s: (s.sector == OTHER, -s.change_pct))


def funding_extremes(rates: Sequence[FundingRate], quote: str, size: int = 6) -> FundingExtremes | None:
    """Media y extremos del funding de los perpetuos de esa moneda cotizada."""
    rows = [
        FundingRow(r.symbol, r.base, r.rate, r.interval_hours, r.rate * (HOURS_PER_YEAR / (r.interval_hours or 8)) * 100)
        for r in rates if r.quote.upper() == quote.upper()
    ]
    if not rows:
        return None
    ordered = sorted(rows, key=lambda r: r.rate)
    return FundingExtremes(
        average=sum(r.rate for r in rows) / len(rows),
        count=len(rows),
        highest=list(reversed(ordered[-size:])),
        lowest=ordered[:size],
    )


def market_pulse(universe: Sequence[Ticker24h], breadth: Breadth, funding: FundingExtremes | None) -> MarketPulse:
    """Índice de 0 (miedo) a 100 (codicia) con lo que publica el propio
    exchange. Cada componente va de 0 a 100:

    - `breadth`: % de los que suben entre los que se movieron.
    - `momentum`: el cambio de BTC (±10 % lleva a 0/100).
    - `volatility`: la mediana del recorrido del día; poca = calma (alto),
      mucha = miedo (bajo); 12.5 % o más lleva a 0.
    - `funding`: la media del funding; 0.01 % por intervalo (lo habitual)
      es ligera codicia, negativo es miedo.

    Es complementario al Fear & Greed (que mira redes, dominancia, etc.)."""
    components: dict[str, float] = {}
    moved = breadth.advancers + breadth.decliners
    if moved:
        components["breadth"] = breadth.advancers / moved * 100
    btc = next((t for t in universe if t.base == "BTC"), None)
    if btc:
        components["momentum"] = _clamp(50 + btc.change_pct * 5)
    if universe:
        components["volatility"] = _clamp(100 - median(range_pct(t) for t in universe) * 8)
    if funding:
        components["funding"] = _clamp(50 + funding.average / 0.0001 * 12.5)

    weights = {"breadth": 0.35, "momentum": 0.3, "volatility": 0.15, "funding": 0.2}
    total = sum(weights[k] for k in components)
    score = sum(components[k] * weights[k] for k in components) / total if total else 50.0
    label = (
        "Extreme fear" if score < 25 else
        "Fear" if score < 45 else
        "Neutral" if score < 55 else
        "Greed" if score < 75 else
        "Extreme greed"
    )
    return MarketPulse(round(score, 1), label, {k: round(v, 1) for k, v in components.items()})


def default_market(exchange) -> str:
    """Spot si el exchange da estadísticas de spot; si no, futuros."""
    markets = {m.value for m in exchange.markets_for(Capability.TICKER_STATS)}
    if not markets:
        raise NotImplementedError(f"{exchange.display_name()} no publica estadísticas de 24h.")
    return "spot" if "spot" in markets else sorted(markets)[0]


def build_overview(
    exchange,
    *,
    quote: str = "USDT",
    market: str | None = None,
    global_source=None,
    sentiment_source=None,
    movers: int = 8,
    top_assets: int = 100,
    fear_greed_days: int = 30,
    now: datetime | None = None,
) -> MarketOverview:
    market = market or default_market(exchange)
    exchange.require(Capability.TICKER_STATS, market)
    errors: list[str] = []

    tickers = exchange.get_tickers_24h(market)
    universe = market_universe(tickers, quote)
    volume = sum(t.volume_quote for t in universe)
    breadth = breadth_of(universe)
    liquid = [t for t in universe if t.volume_quote >= MIN_MOVER_VOLUME] or universe
    by_change = sorted(liquid, key=lambda t: t.change_pct, reverse=True)
    by_base = {t.base: t for t in sorted(universe, key=lambda t: t.volume_quote)}

    funding = None
    if exchange.supports(Capability.FUNDING_RATES):
        try:
            funding = funding_extremes(exchange.get_funding_rates(), quote)
        except Exception as exc:  # noqa: BLE001 -- una sección opcional no tumba el resumen
            logger.warning("funding de %s: %s", exchange.display_name(), exc)
            errors.append(f"Funding rates unavailable: {exc}")

    global_market, assets, fear_greed = None, [], []
    if global_source is not None:
        try:
            global_market = global_source.get_global()
        except Exception as exc:  # noqa: BLE001
            logger.warning("mercado global: %s", exc)
            errors.append(f"Global market data unavailable: {exc}")
        try:
            assets = [replace(a, sparkline_7d=thin(a.sparkline_7d)) for a in global_source.get_top_assets(top_assets)]
        except Exception as exc:  # noqa: BLE001
            logger.warning("ranking por capitalización: %s", exc)
            errors.append(f"Market cap ranking unavailable: {exc}")
    if sentiment_source is not None:
        try:
            fear_greed = sentiment_source.get_fear_greed(fear_greed_days)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fear & greed: %s", exc)
            errors.append(f"Fear & Greed unavailable: {exc}")

    return MarketOverview(
        exchange=exchange.name,
        exchange_label=exchange.display_name(),
        market=market,
        quote=quote.upper(),
        generated_at=now or datetime.now(UTC),
        pairs=len(universe),
        volume_quote=volume,
        breadth=breadth,
        volume_share={
            base: by_base[base].volume_quote / volume * 100 for base in ("BTC", "ETH") if base in by_base and volume
        },
        majors=[_mover(by_base[b]) for b in MAJORS if b in by_base],
        gainers=[_mover(t) for t in by_change[:movers] if t.change_pct > 0],
        losers=[_mover(t) for t in reversed(by_change[-movers:]) if t.change_pct < 0],
        most_active=[_mover(t) for t in sorted(universe, key=lambda t: t.volume_quote, reverse=True)[:movers]],
        sectors=sectors_of(universe),
        pulse=market_pulse(universe, breadth, funding),
        funding=funding,
        global_market=global_market,
        top_assets=assets,
        fear_greed=fear_greed,
        errors=errors,
    )
