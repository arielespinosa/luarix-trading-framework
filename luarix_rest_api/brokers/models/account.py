from django.db import models

from brokers.models.broker import Broker
from core.fields import EncryptedCharField
from core.models import OwnedModel, TimestampedModel


class BrokerAccount(OwnedModel, TimestampedModel):
    broker = models.ForeignKey(Broker, on_delete=models.PROTECT, related_name="accounts", db_column="broker")
    name = models.CharField(max_length=64)
    # Cifradas en reposo (Fernet, ver core/fields.py) -- max_length=512 porque
    # el texto cifrado es bastante mas largo que la credencial original.
    api_key = EncryptedCharField(max_length=512, blank=True)
    api_secret = EncryptedCharField(max_length=512, blank=True)
    api_passphrase = EncryptedCharField(max_length=512, blank=True)  # solo KuCoin
    testnet = models.BooleanField(default=False)
    extra_config = models.JSONField(default=dict, blank=True)  # ej. login/server de MT5
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("owner", "broker", "name")

    def __str__(self):
        return f"{self.broker_id}:{self.name}"
