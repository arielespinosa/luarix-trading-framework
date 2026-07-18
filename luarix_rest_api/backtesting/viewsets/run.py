from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from backtesting.execution.launch import launch_backtest_run
from backtesting.execution.run_log import append_run_log
from backtesting.execution.speed_control import set_speed
from backtesting.models import BacktestRun, BacktestRunStatus
from backtesting.serializers import BacktestRunCreateSerializer, BacktestRunSerializer

MAX_SPEED_SECONDS = 3


class BacktestRunViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]
    filterset_fields = ["strategy"]

    def get_queryset(self):
        return BacktestRun.objects.filter(owner=self.request.user).order_by("-created_at")

    def get_serializer_class(self):
        if self.action == "create":
            return BacktestRunCreateSerializer
        return BacktestRunSerializer

    def create(self, request, *args, **kwargs):
        """`BacktestRunCreateSerializer` (input-only, 6 write fields) nunca
        tuvo `id` -- el `create()` default de DRF devuelve `serializer.data`
        tal cual, así que el POST respondía sin `id` y cualquier caller que
        confiara en el `id` del run recién creado (`launchBacktest()` en el
        frontend, tipado como `Promise<BacktestRun>`) recibía `undefined`.
        Bug real, no solo de esta sesión -- confirmado que rompía tanto el
        stream NDJSON existente como el WebSocket nuevo de progreso (ambos
        arman su URL con ese id). Fix: responder con `BacktestRunSerializer`
        (el de lectura, con todos los campos) en vez del de escritura."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(BacktestRunSerializer(serializer.instance).data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        run = serializer.save(owner=self.request.user, status=BacktestRunStatus.PENDING)
        speed = max(0, min(MAX_SPEED_SECONDS, int(self.request.data.get("speed", 0) or 0)))
        set_speed(run.id, speed)
        launch_backtest_run(run)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        run = self.get_object()
        run.status = BacktestRunStatus.PAUSED
        run.save(update_fields=["status"])
        append_run_log(run, "info", "Run paused by user")
        return Response(BacktestRunSerializer(run).data)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        run = self.get_object()
        run.status = BacktestRunStatus.RUNNING
        run.save(update_fields=["status"])
        append_run_log(run, "info", "Run resumed by user")
        return Response(BacktestRunSerializer(run).data)

    @action(detail=True, methods=["post"])
    def stop(self, request, pk=None):
        run = self.get_object()
        run.status = BacktestRunStatus.CANCELLED
        run.save(update_fields=["status"])
        append_run_log(run, "warning", "Run cancelled by user")
        return Response(BacktestRunSerializer(run).data)

    @action(detail=True, methods=["post"])
    def speed(self, request, pk=None):
        run = self.get_object()
        value = max(0, min(MAX_SPEED_SECONDS, int(request.data.get("speed", 0) or 0)))
        set_speed(run.id, value)
        return Response({"speed": value})
