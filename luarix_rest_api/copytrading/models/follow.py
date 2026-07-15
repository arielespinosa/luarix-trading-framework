from django.conf import settings
from django.db import models

from copytrading.models.trader_profile import TraderProfile


class Follow(models.Model):
    follower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="following")
    trader = models.ForeignKey(TraderProfile, on_delete=models.CASCADE, related_name="followers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("follower", "trader")

    def __str__(self):
        return f"Follow({self.follower_id} -> {self.trader_id})"
