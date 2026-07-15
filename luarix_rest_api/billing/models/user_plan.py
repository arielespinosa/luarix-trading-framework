from django.conf import settings
from django.db import models

from billing.models.plan import Plan
from core.models import TimestampedModel


class UserPlan(TimestampedModel):
    """One-to-one, no `OwnedModel` (que es FK, permite muchos) -- un usuario
    tiene un único plan activo a la vez."""

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="plan")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscribers")

    def __str__(self):
        return f"UserPlan({self.owner_id} -> {self.plan_id})"
