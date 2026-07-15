from django.db import models

from core.models import OwnedModel, TimestampedModel


class ListingCategoryChoices(models.TextChoices):
    TREND = "TREND", "Trend"
    GRID = "GRID", "Grid"
    SCALPING = "SCALPING", "Scalping"
    AI = "AI", "AI"
    ARBITRAGE = "ARBITRAGE", "Arbitrage"
    DCA = "DCA", "DCA"


class MarketplaceListing(OwnedModel, TimestampedModel):
    """Estrategia publicada en el marketplace. Deliberadamente NO tiene FK a
    `strategies.Strategy` -- las métricas de performance son campos
    manuales del autor, desacopladas del motor real de backtesting (ese
    trabajo queda para una pasada futura). `rating`/`reviews_count`/
    `subscribers_count` SÍ se calculan de las relaciones reales
    (MarketplaceReview/MarketplaceSubscription), ver el serializer."""

    slug = models.SlugField(unique=True, max_length=140)
    name = models.CharField(max_length=128)
    tagline = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    thumbnail = models.ImageField(upload_to="marketplace/thumbnails", blank=True, null=True)
    category = models.CharField(max_length=16, choices=ListingCategoryChoices.choices)
    price_cents = models.PositiveIntegerField(default=0)
    return_30d = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    return_all = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    win_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    max_drawdown = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    timeframe = models.CharField(max_length=8, blank=True)
    markets = models.JSONField(default=list, blank=True)
    tags = models.JSONField(default=list, blank=True)
    is_published = models.BooleanField(default=False)

    def __str__(self):
        return self.name
