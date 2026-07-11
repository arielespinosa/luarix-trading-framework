from django.db import models

from core.choices import SideChoices
from core.models import OwnedModel, TimestampedModel
from strategies.models.strategy import Strategy


class ConditionType(OwnedModel, TimestampedModel):
    """Catálogo reutilizable de tipos de condición disponibles en la plataforma
    (ej. "Liquidity Sweep", "Order Block Confluence", "RSI Filter"...). No está
    atado a ninguna estrategia específica ni a la de Luis — cualquier usuario
    puede definir los suyos, y cualquier Strategy los instancia vía Condition."""

    name = models.CharField(max_length=128)
    description = models.TextField(blank=True)

    def __str__(self):
        return self.name


class Condition(TimestampedModel):
    """Instancia de un ConditionType dentro de una Strategy concreta, con sus
    propios overrides de score/lado/required. Una Strategy tiene muchas
    Condition. Ownership se deriva de `strategy.owner`."""

    strategy = models.ForeignKey(Strategy, on_delete=models.CASCADE, related_name="conditions")
    condition_type = models.ForeignKey(ConditionType, on_delete=models.PROTECT, related_name="conditions")
    score = models.IntegerField(default=0)
    applies_to = models.CharField(max_length=4, choices=SideChoices.choices, null=True, blank=True)
    required = models.BooleanField(default=False)

    class Meta:
        unique_together = ("strategy", "condition_type")

    def __str__(self):
        return f"{self.strategy_id}:{self.condition_type_id}={self.score}"
