from django.db import models

from core.models import OwnedModel, TimestampedModel
from marketplace.models.listing import MarketplaceListing


class MarketplaceSubscription(OwnedModel, TimestampedModel):
    """Unsubscribe = borrar la fila, no hay flag `is_active`."""

    listing = models.ForeignKey(MarketplaceListing, on_delete=models.CASCADE, related_name="subscriptions")

    class Meta:
        unique_together = ("listing", "owner")

    def __str__(self):
        return f"MarketplaceSubscription({self.listing_id}, {self.owner_id})"
