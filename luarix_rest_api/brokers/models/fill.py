from django.db import models

from core.choices import SideChoices
from core.models import TimestampedModel
from brokers.models.order import Order


class Fill(TimestampedModel):
    """Mirror de Fill (app/core/models/orders.py). Sin OwnedModel propio: el
    ownership se deriva de `order.owner`."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="fills")
    symbol = models.CharField(max_length=20)
    side = models.CharField(max_length=4, choices=SideChoices.choices)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    price = models.DecimalField(max_digits=20, decimal_places=8)
    fee = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    fee_asset = models.CharField(max_length=16, null=True, blank=True)
    fill_id = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    timestamp = models.DateTimeField()

    def __str__(self):
        return f"Fill({self.symbol} {self.quantity}@{self.price})"
