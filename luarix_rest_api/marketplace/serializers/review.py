from rest_framework import serializers

from marketplace.models import MarketplaceReview


class MarketplaceReviewSerializer(serializers.ModelSerializer):
    reviewer_username = serializers.CharField(source="owner.username", read_only=True)

    class Meta:
        model = MarketplaceReview
        fields = ["id", "listing", "owner", "reviewer_username", "rating", "body", "created_at"]
        read_only_fields = ["id", "owner", "created_at"]

    def validate_rating(self, value):
        if not 1 <= value <= 5:
            raise serializers.ValidationError("El rating debe estar entre 1 y 5.")
        return value
