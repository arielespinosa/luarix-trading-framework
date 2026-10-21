"""Screener: todos los pares de un exchange, filtrados y ordenados."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from luarix_exchange.models.market import FundingRate, Ticker24h

from luarix_trading.market.models import ScreenerRow
from luarix_trading.market.sectors import is_leveraged_token, is_stablecoin, sector_of

SORT_KEYS = ("volume", "change", "range", "last", "symbol", "funding")


def range_pct(ticker: Ticker24h) -> float:
    """Recorrido del día respecto al mínimo, en %."""
    return (ticker.high - ticker.low) / ticker.low * 100 if ticker.low > 0 else 0.0


def is_market_pair(ticker: Ticker24h) -> bool:
    """Fuera stablecoin contra stablecoin y tokens apalancados: no son mercado."""
    return not is_stablecoin(ticker.base) and not is_leveraged_token(ticker.base) and ticker.last > 0


def row_of(ticker: Ticker24h, funding: float | None = None) -> ScreenerRow:
    return ScreenerRow(
        symbol=ticker.symbol, base=ticker.base, quote=ticker.quote, market=ticker.market, last=ticker.last,
        change_pct=ticker.change_pct, high=ticker.high, low=ticker.low, range_pct=range_pct(ticker),
        volume_quote=ticker.volume_quote, sector=sector_of(ticker.base), funding_rate=funding,
    )


def screen(
    tickers: Iterable[Ticker24h],
    *,
    funding: Iterable[FundingRate] | None = None,
    quote: str | None = None,
    min_volume: float = 0.0,
    change_min: float | None = None,
    change_max: float | None = None,
    sectors: Sequence[str] | None = None,
    bases: Sequence[str] | None = None,
    search: str | None = None,
    sort: str = "volume",
    descending: bool = True,
    limit: int | None = None,
) -> list[ScreenerRow]:
    """Las filas del screener.

    - `quote`: solo esa moneda cotizada ("USDT").
    - `min_volume`: volumen mínimo en 24h, en la moneda cotizada.
    - `change_min`/`change_max`: rango del cambio en 24h, en %.
    - `sectors`, `bases`: solo esos sectores / activos base (la watchlist).
    - `search`: texto en el par o en el activo base.
    - `sort`: uno de `SORT_KEYS`.
    """
    if sort not in SORT_KEYS:
        raise ValueError(f"sort debe ser uno de {SORT_KEYS}, no {sort!r}.")
    funding_by_symbol = {f.symbol: f.rate for f in funding or []}
    wanted_sectors = {s for s in sectors or []}
    wanted_bases = {b.upper() for b in bases or []}
    needle = (search or "").strip().upper().replace("/", "").replace("-", "")

    rows: list[ScreenerRow] = []
    for ticker in tickers:
        if not is_market_pair(ticker):
            continue
        if quote and ticker.quote.upper() != quote.upper():
            continue
        if ticker.volume_quote < min_volume:
            continue
        if change_min is not None and ticker.change_pct < change_min:
            continue
        if change_max is not None and ticker.change_pct > change_max:
            continue
        if wanted_bases and ticker.base.upper() not in wanted_bases:
            continue
        if needle and needle not in ticker.symbol.upper().replace("/", "") and needle not in ticker.base.upper():
            continue
        row = row_of(ticker, funding_by_symbol.get(ticker.symbol))
        if wanted_sectors and row.sector not in wanted_sectors:
            continue
        rows.append(row)

    key = {
        "volume": lambda r: r.volume_quote,
        "change": lambda r: r.change_pct,
        "range": lambda r: r.range_pct,
        "last": lambda r: r.last,
        "symbol": lambda r: r.symbol,
        "funding": lambda r: r.funding_rate if r.funding_rate is not None else float("-inf"),
    }[sort]
    rows.sort(key=key, reverse=descending)
    return rows[:limit] if limit else rows
