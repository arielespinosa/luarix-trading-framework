from django.db import models

from core.choices import SideChoices
from core.models import OwnedModel, TimestampedModel
from strategies.models.fractal import Fractal


class Strategy(OwnedModel, TimestampedModel):
    """Configuración de estrategia guardada. Deliberadamente NO incluye los
    highs/lows anual/semestral ni las listas bos/choch/order_blocks/equal_highs/
    equal_lows de StrategyContext (contexts.py) — son estado derivado/transitorio
    recalculado en cada corrida, no configuración persistente. Tampoco tiene FK
    directa a los elementos SMC de `indicators`: son hechos objetivos del mercado
    (symbol+timeframe+tiempo), consultados dinámicamente por rango en vez de
    referenciados 1:1, para no acoplar `indicators` a `strategies`."""

    name = models.CharField(max_length=128)
    symbol = models.CharField(max_length=20)
    capital = models.FloatField()
    start = models.DateTimeField()
    fractal = models.ForeignKey(Fractal, null=True, blank=True, on_delete=models.SET_NULL, related_name="strategies")
    side = models.CharField(max_length=4, choices=SideChoices.choices, default=SideChoices.BUY)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name
