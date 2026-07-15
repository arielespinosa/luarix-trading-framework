from rest_framework import serializers

from core.models import WatchlistItem


class WatchlistItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = WatchlistItem
        fields = ["id", "symbol", "created_at"]
        read_only_fields = ["id", "created_at"]
