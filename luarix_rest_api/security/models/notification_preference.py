from django.db import models

from core.models import OwnedModel, TimestampedModel


class NotificationChannelChoices(models.TextChoices):
    EMAIL = "email", "Email"
    TELEGRAM = "telegram", "Telegram"
    WEBHOOK = "webhook", "Webhook"


class NotificationPreference(OwnedModel, TimestampedModel):
    """Un booleano por (canal, setting_key). Las etiquetas/descripciones de
    cada setting_key son metadata de UI (`lib/settings-data.ts`), no dato de
    usuario -- acá solo se persiste si está prendido o apagado."""

    channel = models.CharField(max_length=16, choices=NotificationChannelChoices.choices)
    setting_key = models.CharField(max_length=64)
    enabled = models.BooleanField(default=True)

    class Meta:
        unique_together = ("owner", "channel", "setting_key")

    def __str__(self):
        return f"NotificationPreference({self.owner_id}, {self.channel}, {self.setting_key})"
