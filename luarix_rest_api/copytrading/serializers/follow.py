from rest_framework import serializers

from copytrading.models import Follow


class FollowSerializer(serializers.ModelSerializer):
    class Meta:
        model = Follow
        fields = ["id", "follower", "trader", "created_at"]
        read_only_fields = ["id", "follower", "created_at"]

    def validate(self, attrs):
        if self.context["request"].method == "POST":
            trader = attrs.get("trader")
            if trader and trader.owner_id == self.context["request"].user.id:
                raise serializers.ValidationError(
                    {"trader": "No puedes seguir tu propio perfil de trader."}
                )
        return attrs
