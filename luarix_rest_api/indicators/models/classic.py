from django.db import models

from core.models import OwnedModel, TimestampedModel


class BB50Config(OwnedModel, TimestampedModel):
    """Preset reutilizable para el indicador Bollinger Bands(50). Sin modelo de
    elemento: produce una serie densa (un valor por vela), no eventos discretos."""

    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=50)
    std = models.FloatField(default=2.0)

    def __str__(self):
        return self.name or f"BB50({self.length},{self.std})"


class StochasticConfig(OwnedModel, TimestampedModel):
    """Preset reutilizable para el Stochastic Oscillator. Sin modelo de elemento
    por el mismo motivo que BB50Config (serie densa, no eventos)."""

    name = models.CharField(max_length=64, blank=True)
    length = models.IntegerField(default=14)
    d_length = models.IntegerField(default=3)
    upper_trigger = models.FloatField(default=80.0)
    lower_trigger = models.FloatField(default=20.0)

    def __str__(self):
        return self.name or f"Stochastic({self.length},{self.d_length})"
