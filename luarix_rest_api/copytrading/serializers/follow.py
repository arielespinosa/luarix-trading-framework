from rest_framework import serializers

from copytrading.models import Follow


class FollowSerializer(serializers.ModelSerializer):
    class Meta:
        model = Follow
        fields = ["id", "follower", "trader", "created_at"]
        read_only_fields = ["id", "follower", "created_at"]
