from django.db import models

from core.models import OwnedModel, TimestampedModel


class AvailableBrokerChoices(models.TextChoices):
    """Mirror de app/brokers/factory.py::AvailableBrokers."""

    PAPER = "PAPER", "Paper"
    BINANCE = "BINANCE", "Binance"
    BITUNIX = "BITUNIX", "Bitunix"
    KUCOIN = "KUCOIN", "KuCoin"
    MT5 = "MT5", "MetaTrader 5"


class BrokerAccount(OwnedModel, TimestampedModel):
    broker = models.CharField(max_length=16, choices=AvailableBrokerChoices.choices)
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
        return f"{self.broker}:{self.name}"
