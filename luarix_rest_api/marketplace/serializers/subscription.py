from rest_framework import serializers

from marketplace.models import MarketplaceSubscription


class MarketplaceSubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = MarketplaceSubscription
        fields = ["id", "listing", "owner", "created_at"]
        read_only_fields = ["id", "owner", "created_at"]
