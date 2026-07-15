from django.db import models

from core.models import TimestampedModel


class Plan(TimestampedModel):
    """Catálogo compartido de planes, no owner-scoped -- mismo criterio que
    `core.Instrument`. `price_cents` es nullable: el plan "Enterprise" no
    tiene precio numérico ("Custom")."""

    id = models.SlugField(primary_key=True, max_length=32)
    name = models.CharField(max_length=64)
    price_cents = models.PositiveIntegerField(null=True, blank=True)
    cadence = models.CharField(max_length=16, blank=True)
    highlights = models.JSONField(default=list, blank=True)

    def __str__(self):
        return self.name
