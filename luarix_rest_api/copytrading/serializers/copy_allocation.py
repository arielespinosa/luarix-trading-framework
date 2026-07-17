from rest_framework import serializers

from copytrading.models import CopyAllocation, CopyAllocationStatusChoices


class CopyAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = CopyAllocation
        fields = [
            "id", "owner", "trader", "allocated_amount", "status", "pnl", "pnl_pct",
            "stopped_at", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "owner", "pnl", "pnl_pct", "stopped_at", "created_at", "updated_at"]

    def validate(self, attrs):
        trader = attrs.get("trader") or (self.instance and self.instance.trader)
        if trader and self.context["request"].method == "POST":
            existing = CopyAllocation.objects.filter(
                owner=self.context["request"].user,
                trader=trader,
                status=CopyAllocationStatusChoices.ACTIVE,
            ).exists()
            if existing:
                raise serializers.ValidationError(
                    {"trader": "Ya tienes una allocation activa para este trader. Deten la copia actual primero."}
                )
        return attrs
