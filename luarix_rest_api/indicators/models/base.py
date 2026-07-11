from django.db import models

from core.choices import SourceChoices, TimeframeChoices
from core.models import OwnedModel, TimestampedModel


class IndicatorElementBase(OwnedModel, TimestampedModel):
    """
    Base común para todo elemento SMC/indicador/análisis detectado o creado
    manualmente sobre un symbol+timeframe (ver docs/plans en el repo raíz para
    el porqué de `source`/`detection_run`: un futuro endpoint de cálculo escribe
    con source=DETECTED, mientras que el CRUD de /indicators admite creación
    manual con source=MANUAL).
    """

    symbol = models.CharField(max_length=20, db_index=True)
    timeframe = models.CharField(max_length=4, choices=TimeframeChoices.choices, db_index=True)
    source = models.CharField(max_length=10, choices=SourceChoices.choices, default=SourceChoices.MANUAL)
    detection_run = models.ForeignKey(
        "indicators.DetectionRun",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="%(class)s_set",
    )

    class Meta:
        abstract = True
        indexes = [models.Index(fields=["symbol", "timeframe"])]
