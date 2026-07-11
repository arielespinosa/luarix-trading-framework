from django.db import models

from core.choices import DirectionChoices
from core.models.abstracts import OwnedModel, TimestampedModel
from indicators.models.base import IndicatorElementBase


class DivergenceTypeChoices(models.TextChoices):
    REGULAR_BULLISH = "regular_bullish", "Regular Bullish"
    HIDDEN_BULLISH = "hidden_bullish", "Hidden Bullish"
    REGULAR_BEARISH = "regular_bearish", "Regular Bearish"
    HIDDEN_BEARISH = "hidden_bearish", "Hidden Bearish"


class DivergenceConfig(OwnedModel, TimestampedModel):
    """El Python original recibe la serie del indicador como parámetro dinámico
    (divergence(indicator: Series, length=5)), no como campo fijo — source_indicator
    registra cuál se usó (ej. "stochastic_slow_k")."""

    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=5)
    source_indicator = models.CharField(max_length=64)

    def __str__(self):
        return self.name or f"DivergenceConfig({self.source_indicator})"


class Divergence(IndicatorElementBase):
    divergence_type = models.CharField(max_length=32, choices=DivergenceTypeChoices.choices)
    direction = models.IntegerField(choices=DirectionChoices.choices)
    price = models.FloatField()
    prior_time = models.DateTimeField(null=True, blank=True)
    prior_price = models.FloatField()
    indicator_value = models.FloatField()
    prior_indicator_value = models.FloatField()
    bar_index = models.IntegerField()
    config = models.ForeignKey(DivergenceConfig, null=True, blank=True, on_delete=models.SET_NULL, related_name="divergences")

    def __str__(self):
        return f"Divergence({self.divergence_type}@{self.price})"
