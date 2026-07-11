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
