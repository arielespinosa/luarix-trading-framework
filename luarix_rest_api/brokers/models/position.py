from django.db import models

from core.choices import SideChoices
from core.models import OwnedModel, TimestampedModel
from brokers.models.account import BrokerAccount
from brokers.models.order import Order


class Position(OwnedModel, TimestampedModel):
    """Mirror de PaperPosition (app/brokers/paper.py)."""

    broker_account = models.ForeignKey(BrokerAccount, on_delete=models.PROTECT, related_name="positions")
    strategy = models.ForeignKey(
        "strategies.Strategy", null=True, blank=True, on_delete=models.SET_NULL, related_name="positions"
    )
    entry_order = models.ForeignKey(
        Order, null=True, blank=True, on_delete=models.SET_NULL, related_name="opened_positions"
    )
    symbol = models.CharField(max_length=20)
    side = models.CharField(max_length=4, choices=SideChoices.choices)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    entry_price = models.DecimalField(max_digits=20, decimal_places=8)
    entry_time = models.DateTimeField()
    oco_id = models.CharField(max_length=64, null=True, blank=True)
    closed = models.BooleanField(default=False)
    exit_price = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    pnl = models.DecimalField(max_digits=20, decimal_places=8, default=0)

    def __str__(self):
        return f"Position({self.side} {self.symbol} {self.quantity}@{self.entry_price})"
