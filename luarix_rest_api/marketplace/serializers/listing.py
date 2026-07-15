from rest_framework import serializers

from marketplace.models import MarketplaceListing


class MarketplaceListingSerializer(serializers.ModelSerializer):
    """`rating`/`reviews_count`/`subscribers_count` se calculan de verdad
    desde las relaciones reales (Review/Subscription) -- a diferencia de
    los campos de performance (return_30d, etc.), que son manuales del
    autor."""

    rating = serializers.SerializerMethodField()
    reviews_count = serializers.SerializerMethodField()
    subscribers_count = serializers.SerializerMethodField()
    owner_username = serializers.CharField(source="owner.username", read_only=True)

    class Meta:
        model = MarketplaceListing
        fields = [
            "id", "slug", "name", "tagline", "description", "thumbnail", "category",
            "price_cents", "return_30d", "return_all", "win_rate", "max_drawdown",
            "timeframe", "markets", "tags", "is_published", "owner", "owner_username",
            "rating", "reviews_count", "subscribers_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "owner", "created_at", "updated_at"]

    def get_rating(self, obj) -> float:
        reviews = obj.reviews.all()
        if not reviews:
            return 0.0
        return round(sum(r.rating for r in reviews) / len(reviews), 1)

    def get_reviews_count(self, obj) -> int:
        return obj.reviews.count()

    def get_subscribers_count(self, obj) -> int:
        return obj.subscriptions.count()
