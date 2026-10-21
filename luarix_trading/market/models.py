"""Lo que devuelve la API de mercado: dataclasses planas, serializables con
`to_dict` (fechas en ISO 8601), para que el backend las sirva tal cual."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime
from typing import Any

from luarix_exchange.models.global_market import AssetMarketCap, FearGreed, GlobalMarket


@dataclass(frozen=True)
class Mover:
    """Un par destacado: por cambio en 24h o por volumen."""

    symbol: str
    base: str
    quote: str
    last: float
    change_pct: float
    volume_quote: float
    sector: str


@dataclass(frozen=True)
class Breadth:
    """Amplitud: cuántos pares suben, bajan o quedan planos."""

    advancers: int
    decliners: int
    unchanged: int

    @property
    def total(self) -> int:
        return self.advancers + self.decliners + self.unchanged


@dataclass(frozen=True)
class SectorPerformance:
    """Un sector: cambio medio ponderado por volumen y su par más fuerte."""

    sector: str
    change_pct: float
    volume_quote: float
    count: int
    leader: Mover | None = None


@dataclass(frozen=True)
class FundingRow:
    symbol: str
    base: str
    rate: float              # fracción por intervalo
    interval_hours: float
    annualized_pct: float    # rate × intervalos por año × 100


@dataclass(frozen=True)
class FundingExtremes:
    """El funding de los perpetuos: media y los extremos de cada lado."""

    average: float
    count: int
    highest: list[FundingRow] = field(default_factory=list)
    lowest: list[FundingRow] = field(default_factory=list)


@dataclass(frozen=True)
class MarketPulse:
    """Índice propio de 0 a 100 (miedo → codicia) a partir de lo que el
    exchange publica; cada componente también de 0 a 100."""

    score: float
    label: str
    components: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class MarketOverview:
    exchange: str
    exchange_label: str
    market: str
    quote: str
    generated_at: datetime
    # Pares del universo (la moneda cotizada pedida, sin stablecoins ni
    # tokens apalancados, con un volumen mínimo).
    pairs: int
    volume_quote: float
    breadth: Breadth
    # Cuota del volumen del exchange, en %: {"BTC": 31.2, "ETH": 12.4}
    volume_share: dict[str, float]
    majors: list[Mover]
    gainers: list[Mover]
    losers: list[Mover]
    most_active: list[Mover]
    sectors: list[SectorPerformance]
    pulse: MarketPulse
    funding: FundingExtremes | None = None
    global_market: GlobalMarket | None = None
    top_assets: list[AssetMarketCap] = field(default_factory=list)
    fear_greed: list[FearGreed] = field(default_factory=list)
    # Lo que no se pudo obtener (una fuente caída), en texto: la sección
    # queda vacía y la pantalla dice por qué, en vez de fallar entera.
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ScreenerRow:
    symbol: str
    base: str
    quote: str
    market: str
    last: float
    change_pct: float
    high: float
    low: float
    range_pct: float          # (high - low) / low × 100
    volume_quote: float
    sector: str
    funding_rate: float | None = None


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def to_dict(obj: Any) -> Any:
    """Cualquier modelo de mercado (o lista de ellos) a tipos JSON."""
    return _plain(obj)
