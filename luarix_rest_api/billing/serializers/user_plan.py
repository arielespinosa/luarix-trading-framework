from rest_framework import serializers

from billing.models import UserPlan
from billing.serializers.plan import PlanSerializer


class UserPlanSerializer(serializers.ModelSerializer):
    plan = PlanSerializer(read_only=True)

    class Meta:
        model = UserPlan
        fields = ["plan", "created_at", "updated_at"]
        read_only_fields = fields
