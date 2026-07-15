from django.db import models

from core.models import OwnedModel, TimestampedModel
from copytrading.models.trader_profile import TraderProfile


class CopyAllocationStatusChoices(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    STOPPED = "STOPPED", "Stopped"


class CopyAllocation(OwnedModel, TimestampedModel):
    """`pnl`/`pnl_pct` son de solo lectura y siempre 0 -- no existe todavía
    un motor real de ejecución de copia (queda para una pasada futura). El
    frontend debe mostrar "P&L tracking coming soon" en vez de fingir un
    número."""

    trader = models.ForeignKey(TraderProfile, on_delete=models.PROTECT, related_name="copiers")
    allocated_amount = models.DecimalField(max_digits=20, decimal_places=2)
    status = models.CharField(
        max_length=8, choices=CopyAllocationStatusChoices.choices, default=CopyAllocationStatusChoices.ACTIVE
    )
    pnl = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    pnl_pct = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    stopped_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"CopyAllocation({self.owner_id} -> {self.trader_id}, {self.status})"
