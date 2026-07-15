from django.db import models

from core.models import OwnedModel, TimestampedModel
from marketplace.models.listing import MarketplaceListing


class MarketplaceReview(OwnedModel, TimestampedModel):
    listing = models.ForeignKey(MarketplaceListing, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField()
    body = models.TextField(blank=True)

    class Meta:
        unique_together = ("listing", "owner")

    def __str__(self):
        return f"MarketplaceReview({self.listing_id}, {self.owner_id}, {self.rating})"
