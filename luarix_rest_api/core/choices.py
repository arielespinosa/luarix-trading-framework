from django.db import models


class TimeframeChoices(models.TextChoices):
    S1 = "1s", "1s"
    M1 = "1m", "1m"
    M3 = "3m", "3m"
    M5 = "5m", "5m"
    M15 = "15m", "15m"
    M30 = "30m", "30m"
    H1 = "1h", "1h"
    H2 = "2h", "2h"
    H4 = "4h", "4h"
    H6 = "6h", "6h"
    H8 = "8h", "8h"
    H12 = "12h", "12h"
    D1 = "1d", "1d"
    D3 = "3d", "3d"
    W1 = "1w", "1w"
    MONTH1 = "1M", "1M"
    # Sintéticas -- ningún broker real (Binance, Bitunix) ofrece un
    # intervalo nativo por encima de "1M". Se sirven agregando (resample)
    # las velas "1M" ya cacheadas -- ver `marketdata/synthetic_timeframes.py`,
    # nunca se le piden directo a un broker (`marketdata/services.py::
    # ensure_coverage`/`marketdata/coverage.py::ensure_full_coverage` las
    # redirigen a asegurar "1M" en su lugar).
    MONTH3 = "3M", "3M"
    MONTH6 = "6M", "6M"
    MONTH12 = "12M", "12M"


# pandas no entiende "1m"/"1h" tal cual (offset aliases distintos) — mapeo
# explícito a los alias que sí acepta pd.date_range/pd.Timedelta. Única fuente
# de verdad para esto (antes duplicado en marketdata/services.py).
TIMEFRAME_PANDAS_FREQ = {
    TimeframeChoices.S1: "1s", TimeframeChoices.M1: "1min", TimeframeChoices.M3: "3min",
    TimeframeChoices.M5: "5min", TimeframeChoices.M15: "15min", TimeframeChoices.M30: "30min",
    TimeframeChoices.H1: "1h", TimeframeChoices.H2: "2h", TimeframeChoices.H4: "4h",
    TimeframeChoices.H6: "6h", TimeframeChoices.H8: "8h", TimeframeChoices.H12: "12h",
    TimeframeChoices.D1: "1D", TimeframeChoices.D3: "3D", TimeframeChoices.W1: "1W",
    TimeframeChoices.MONTH1: "1MS", TimeframeChoices.MONTH3: "3MS",
    TimeframeChoices.MONTH6: "6MS", TimeframeChoices.MONTH12: "12MS",
}


class SideChoices(models.TextChoices):
    BUY = "BUY", "Buy"
    SELL = "SELL", "Sell"


class TrendChoices(models.IntegerChoices):
    BEARISH = -1, "Bearish"
    BULLISH = 1, "Bullish"


class DirectionChoices(models.IntegerChoices):
    BULLISH = 1, "Bullish"
    BEARISH = -1, "Bearish"


class SourceChoices(models.TextChoices):
    MANUAL = "manual", "Manual"
    DETECTED = "detected", "Detected"
