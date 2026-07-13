from django.db import models

from brokers.models.broker import Broker
from core.models import OwnedModel, TimestampedModel


class BrokerAccount(OwnedModel, TimestampedModel):
    broker = models.ForeignKey(Broker, on_delete=models.PROTECT, related_name="accounts", db_column="broker")
    name = models.CharField(max_length=64)
    # TODO: cifrar api_key/api_secret (ej. django-fernet-fields) antes de producción.
    api_key = models.CharField(max_length=255, blank=True)
    api_secret = models.CharField(max_length=255, blank=True)
    api_passphrase = models.CharField(max_length=255, blank=True)  # solo KuCoin
    testnet = models.BooleanField(default=False)
    extra_config = models.JSONField(default=dict, blank=True)  # ej. login/server de MT5
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("owner", "broker", "name")

    def __str__(self):
        return f"{self.broker_id}:{self.name}"
