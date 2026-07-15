from rest_framework import serializers

from copytrading.models import CopyAllocation


class CopyAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = CopyAllocation
        fields = [
            "id", "owner", "trader", "allocated_amount", "status", "pnl", "pnl_pct",
            "stopped_at", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "owner", "pnl", "pnl_pct", "stopped_at", "created_at", "updated_at"]
