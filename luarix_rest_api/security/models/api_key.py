import hashlib
import secrets

from django.db import models

from core.models import OwnedModel, TimestampedModel


class PersonalApiKey(OwnedModel, TimestampedModel):
    """Tokens emitidos por Luarix para integraciones propias del usuario --
    distintos de las credenciales de `BrokerAccount` (esas son del exchange,
    no de Luarix). La key cruda nunca se persiste, solo su hash."""

    label = models.CharField(max_length=128)
    key_prefix = models.CharField(max_length=24)
    key_hash = models.CharField(max_length=128)
    scopes = models.JSONField(default=list, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    @staticmethod
    def generate_raw_key() -> str:
        return f"lrx_live_{secrets.token_hex(20)}"

    @staticmethod
    def hash_key(raw: str) -> str:
        return hashlib.sha256(raw.encode()).hexdigest()

    @staticmethod
    def prefix_for(raw: str) -> str:
        return f"{raw[:9]}••••••••{raw[-4:]}"

    def __str__(self):
        return f"PersonalApiKey({self.label})"
