from indicators.models import EqualLevel, FairValueGap, LiquiditySweep, OrderBlock, StructureEvent, Swing
from indicators.serializers.smc import (
    EqualLevelSerializer,
    FairValueGapSerializer,
    LiquiditySweepSerializer,
    OrderBlockSerializer,
    StructureEventSerializer,
    SwingSerializer,
)
from indicators.viewsets.smc_base import SMCElementReadOnlyViewSet


class SwingViewSet(SMCElementReadOnlyViewSet):
    queryset = Swing.objects.all()
    serializer_class = SwingSerializer
    time_field = "timestamp"
    filterset_fields = ["is_high", "crossed", "swing_type"]


class StructureEventViewSet(SMCElementReadOnlyViewSet):
    queryset = StructureEvent.objects.all()
    serializer_class = StructureEventSerializer
    time_field = "broken_time"
    filterset_fields = ["structure", "direction"]


class OrderBlockViewSet(SMCElementReadOnlyViewSet):
    queryset = OrderBlock.objects.all()
    serializer_class = OrderBlockSerializer
    time_field = "timestamp"
    filterset_fields = ["direction", "mitigated"]


class LiquiditySweepViewSet(SMCElementReadOnlyViewSet):
    queryset = LiquiditySweep.objects.all()
    serializer_class = LiquiditySweepSerializer
    time_field = "timestamp"
    filterset_fields = ["direction", "swept_level_type"]


class FairValueGapViewSet(SMCElementReadOnlyViewSet):
    queryset = FairValueGap.objects.all()
    serializer_class = FairValueGapSerializer
    time_field = "left_time"
    filterset_fields = ["direction", "filled"]


class EqualLevelViewSet(SMCElementReadOnlyViewSet):
    queryset = EqualLevel.objects.all()
    serializer_class = EqualLevelSerializer
    time_field = "second_time"
    filterset_fields = ["bullish", "mitigated"]
