from django.db import models

from core.choices import SideChoices
from core.models import OwnedModel, TimestampedModel
from brokers.models.account import BrokerAccount


class OrderTypeChoices(models.TextChoices):
    MARKET = "MARKET", "Market"
    LIMIT = "LIMIT", "Limit"


class TimeInForceChoices(models.TextChoices):
    GTC = "GTC", "Good Till Cancel"
    IOC = "IOC", "Immediate Or Cancel"
    FOK = "FOK", "Fill Or Kill"


class OrderStatusChoices(models.TextChoices):
    """Mirror de app/core/models/orders.py::OrderStatus."""

    NEW = "NEW", "New"
    PARTIALLY_FILLED = "PARTIALLY_FILLED", "Partially Filled"
    FILLED = "FILLED", "Filled"
    CANCELED = "CANCELED", "Canceled"
    REJECTED = "REJECTED", "Rejected"
    TAKE_PROFIT_ACTIVATED = "TAKE_PROFIT_ACTIVATED", "Take Profit Activated"
    STOP_LOSE_ACTIVATED = "STOP_LOSE_ACTIVATED", "Stop Lose Activated"


class Order(OwnedModel, TimestampedModel):
    """Mirror de OrderRequest+OrderAck (app/core/models/orders.py) fusionados
    en una sola fila persistida."""

    broker_account = models.ForeignKey(BrokerAccount, on_delete=models.PROTECT, related_name="orders")
    strategy = models.ForeignKey(
        "strategies.Strategy", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders"
    )
    symbol = models.CharField(max_length=20)
    side = models.CharField(max_length=4, choices=SideChoices.choices)
    order_type = models.CharField(max_length=8, choices=OrderTypeChoices.choices, default=OrderTypeChoices.LIMIT)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    price = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    time_in_force = models.CharField(max_length=3, choices=TimeInForceChoices.choices, null=True, blank=True)
    status = models.CharField(max_length=24, choices=OrderStatusChoices.choices, default=OrderStatusChoices.NEW)
    client_order_id = models.CharField(max_length=64, unique=True)
    exchange_order_id = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    oco_list_id = models.CharField(max_length=64, null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    raw_response = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.side} {self.symbol} {self.quantity}@{self.price}"
