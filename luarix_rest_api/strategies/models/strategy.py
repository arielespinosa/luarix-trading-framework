from django.db import models

from core.choices import SideChoices
from core.models import Instrument, OwnedModel, TimestampedModel


class Strategy(OwnedModel, TimestampedModel):
    """Configuración de estrategia guardada. Deliberadamente NO incluye los
    highs/lows anual/semestral ni las listas bos/choch/order_blocks/equal_highs/
    equal_lows de StrategyContext (contexts.py) — son estado derivado/transitorio
    recalculado en cada corrida, no configuración persistente. Tampoco tiene FK
    directa a la MAYORÍA de los elementos SMC de `indicators`: son hechos
    objetivos del mercado (symbol+timeframe+tiempo), consultados dinámicamente
    por rango en vez de referenciados 1:1, para no acoplar `indicators` a
    `strategies`. `fractal` es la única excepción deliberada: es un contexto
    macro elegido a mano para ESTA estrategia (no una serie temporal a
    consultar por rango), ver indicators.models.smc.Fractal."""

    name = models.CharField(max_length=128)
    symbol = models.ForeignKey(Instrument, on_delete=models.PROTECT, related_name="strategies", db_column="symbol")
    capital = models.FloatField()
    start = models.DateTimeField()
    fractal = models.ForeignKey(
        "indicators.Fractal", null=True, blank=True, on_delete=models.SET_NULL, related_name="strategies"
    )
    side = models.CharField(max_length=4, choices=SideChoices.choices, default=SideChoices.BUY)
    logs = models.JSONField(default=list, blank=True)  # narrativa curada, se acumula pasada a pasada (ver workflows/execution/log_utils.py)

    @property
    def status(self):
        """Deriva de WorkflowGraph.status (no se duplica como columna, para
        no repetir el problema de doble fuente de verdad que ya se corrigió
        con is_active). Import local: `strategies` no importa `workflows` a
        nivel de módulo (misma convención que workflows/models/graph.py usa
        en la dirección opuesta con la FK string "strategies.Strategy")."""
        from workflows.models import WorkflowGraphStatus

        graph = getattr(self, "workflow_graph", None)
        return graph.status if graph is not None else WorkflowGraphStatus.DRAFT

    def __str__(self):
        return self.name
