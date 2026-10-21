"""Sector de cada activo, para agrupar el mercado como lo lee un trader.

Mapa curado a mano de los activos más negociados (no hay una fuente pública
y estable que lo dé por par). Lo que no está va a "Other": mejor sin sector
que en uno equivocado. Las stablecoins y los tokens apalancados no son
mercado propiamente dicho y se excluyen de resúmenes y screener.
"""

from __future__ import annotations

import re

OTHER = "Other"

_SECTORS: dict[str, tuple[str, ...]] = {
    "Layer 1": (
        "BTC", "ETH", "SOL", "BNB", "ADA", "AVAX", "DOT", "TRX", "TON", "NEAR", "APT", "SUI", "ATOM", "ALGO",
        "XLM", "XRP", "HBAR", "ICP", "EGLD", "KAS", "SEI", "INJ", "FTM", "S", "TIA", "EOS", "XTZ", "VET", "LTC",
        "BCH", "ETC", "KAVA", "FLOW", "MINA", "IOTA", "NEO", "QTUM", "ONE", "CELO", "BERA", "HYPE", "XDC", "CFX",
    ),
    "Layer 2": ("ARB", "OP", "MATIC", "POL", "STRK", "IMX", "MNT", "ZK", "METIS", "MANTA", "BLAST", "SCR", "LRC", "SKL", "BOBA", "CELR"),
    "DeFi": (
        "UNI", "AAVE", "MKR", "SKY", "LDO", "CRV", "COMP", "SNX", "SUSHI", "1INCH", "DYDX", "GMX", "PENDLE", "JUP",
        "RAY", "CAKE", "BAL", "YFI", "ENA", "ETHFI", "EIGEN", "JTO", "RUNE", "CVX", "FXS", "LQTY", "AERO", "MORPHO",
        "ONDO", "RPL", "SSV", "ZRX", "BAND", "UMA", "COW", "ORCA", "DRIFT",
    ),
    "Meme": (
        "DOGE", "SHIB", "PEPE", "BONK", "WIF", "FLOKI", "TRUMP", "BOME", "MEME", "POPCAT", "MEW", "NEIRO", "TURBO",
        "BRETT", "PNUT", "GOAT", "MOG", "PENGU", "FARTCOIN", "DOGS", "1000SATS", "SATS", "ORDI", "BABYDOGE", "PEOPLE",
    ),
    "AI": ("FET", "RNDR", "RENDER", "TAO", "AGIX", "OCEAN", "WLD", "AKT", "ARKM", "VIRTUAL", "AI16Z", "GRASS", "IO", "AIXBT", "NMR", "PHB", "CGPT"),
    "Gaming & Metaverse": ("AXS", "SAND", "MANA", "GALA", "ENJ", "ILV", "YGG", "BEAM", "PIXEL", "RON", "APE", "MAGIC", "PRIME", "NOT", "SUPER", "XAI"),
    "Exchange": ("OKB", "CRO", "KCS", "GT", "LEO", "HT", "BGB", "MX", "WOO"),
    "Oracle & Data": ("LINK", "PYTH", "API3", "TRB", "GRT", "UMA", "BAND"),
    "Infrastructure": ("FIL", "AR", "STX", "HNT", "THETA", "QNT", "IOTX", "ANKR", "STORJ", "LPT", "GLM", "W", "ZRO", "AXL", "JASMY", "ROSE"),
    "Privacy": ("XMR", "ZEC", "DASH", "SCRT", "ZEN"),
    "RWA": ("OM", "POLYX", "CFG", "TRU", "PLUME", "MPL"),
}

SECTOR_OF: dict[str, str] = {}
for _sector, _bases in _SECTORS.items():
    for _base in _bases:
        SECTOR_OF.setdefault(_base, _sector)

SECTORS: tuple[str, ...] = (*_SECTORS, OTHER)

STABLECOINS = frozenset({
    "USDT", "USDC", "BUSD", "TUSD", "FDUSD", "DAI", "USDP", "USDD", "PYUSD", "USDE", "USD1", "FRAX", "LUSD",
    "EURC", "EURI", "AEUR", "EUR", "USD", "GBP", "TRY", "BRL", "UST", "USTC", "XUSD", "RLUSD", "BFUSD",
})

# BTCUP, ETHDOWN, XRPBULL... Binance los publicó como pares normales. Lista
# cerrada de subyacentes: un sufijo suelto marcaría monedas reales (SYRUP).
_LEVERAGED = re.compile(
    r"^(BTC|ETH|BNB|XRP|ADA|DOT|LINK|LTC|TRX|EOS|XTZ|SUSHI|AAVE|UNI|FIL|YFI|SXP|1INCH|BCH|XLM)(UP|DOWN|BULL|BEAR)$"
)


def sector_of(base: str) -> str:
    """El sector del activo (`"Other"` si no está en el mapa). Los activos
    escalados por 1000 (`1000PEPE`, `1000SHIB` en futuros) son el mismo."""
    key = base.upper()
    if key not in SECTOR_OF and key.startswith(("1000000", "1000")) and key not in ("1000SATS",):
        key = key.lstrip("0123456789") or key
    return SECTOR_OF.get(key, OTHER)


def is_stablecoin(base: str) -> bool:
    return base.upper() in STABLECOINS


def is_leveraged_token(base: str) -> bool:
    return bool(_LEVERAGED.match(base.upper()))
