from rest_framework import serializers

from copytrading.models import TraderProfile, CopyAllocation, CopyAllocationStatusChoices


class TraderProfileSerializer(serializers.ModelSerializer):
    avatar = serializers.ImageField(source="owner.avatar", read_only=True)
    username = serializers.CharField(source="owner.username", read_only=True)
    followers_count = serializers.SerializerMethodField()
    copiers_count = serializers.SerializerMethodField()

    class Meta:
        model = TraderProfile
        fields = [
            "id", "owner", "username", "avatar", "handle", "bio", "location", "verified",
            "risk_score", "return_30d", "return_year", "win_rate", "max_drawdown",
            "aum_cents", "trades_count", "markets", "profit_share_pct",
            "followers_count", "copiers_count",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "owner", "verified", "created_at", "updated_at"]

    def get_followers_count(self, obj) -> int:
        return obj.followers.count()

    def get_copiers_count(self, obj) -> int:
        return CopyAllocation.objects.filter(
            trader=obj, status=CopyAllocationStatusChoices.ACTIVE
        ).count()
