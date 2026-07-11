from django.db import models

from core.choices import TrendChoices
from core.models import OwnedModel, TimestampedModel


class Fractal(OwnedModel, TimestampedModel):
    """El fractal marcado MANUALMENTE por Luis — define el contexto institucional
    de toda la estrategia IPDA. Mirror exacto de app/core/models/market.py::Fractal.
    NO confundir con indicators.SwingFractal (patrón técnico de swings, sin relación
    con este concepto)."""

    symbol = models.CharField(max_length=20)
    high = models.FloatField()
    low = models.FloatField()
    trend = models.IntegerField(choices=TrendChoices.choices)
    start_date = models.DateTimeField()
    high_index = models.IntegerField(null=True, blank=True)
    low_index = models.IntegerField(null=True, blank=True)

    def __str__(self):
        return f"Fractal({self.symbol}, {self.high}/{self.low})"
