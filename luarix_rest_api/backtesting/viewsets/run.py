import json
import time

from django.http import StreamingHttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from backtesting.models import BacktestRun, BacktestRunStatus
from backtesting.serializers import BacktestRunCreateSerializer, BacktestRunSerializer
from backtesting.tasks import run_backtest_task
from workflows.models import NodeExecutionLog

STREAM_POLL_SECONDS = 0.3
STREAM_TIMEOUT_SECONDS = 600
TERMINAL_STATUSES = {BacktestRunStatus.COMPLETED, BacktestRunStatus.FAILED, BacktestRunStatus.CANCELLED}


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
        run_backtest_task.delay(run.id)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        run = self.get_object()
        run.status = BacktestRunStatus.PAUSED
        run.save(update_fields=["status"])
        return Response(BacktestRunSerializer(run).data)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        run = self.get_object()
        run.status = BacktestRunStatus.RUNNING
        run.save(update_fields=["status"])
        return Response(BacktestRunSerializer(run).data)

    @action(detail=True, methods=["post"])
    def stop(self, request, pk=None):
        run = self.get_object()
        run.status = BacktestRunStatus.CANCELLED
        run.save(update_fields=["status"])
        return Response(BacktestRunSerializer(run).data)

    @action(detail=True, methods=["get"])
    def stream(self, request, pk=None):
        run = self.get_object()
        return StreamingHttpResponse(self._event_stream(run), content_type="application/x-ndjson")

    @staticmethod
    def _event_stream(run: BacktestRun):
        """Sondea NodeExecutionLog (que el motor ya escribe fila por fila) y
        BacktestRun para emitir NDJSON — ver plan de sesión: sin WebSocket/
        Redis, mismo espíritu que el fetch-stream del AI Copilot del frontend."""
        last_log_id = 0
        last_snapshot = None

        deadline = time.monotonic() + STREAM_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            run.refresh_from_db()

            if run.workflow_run_id:
                logs = (
                    NodeExecutionLog.objects.filter(run_id=run.workflow_run_id, id__gt=last_log_id)
                    .select_related("node")
                    .order_by("id")
                )
                for log in logs:
                    last_log_id = log.id
                    yield json.dumps({
                        "type": "node",
                        "node_client_id": log.node.client_id,
                        "node_type_id": log.node.type_id,
                        "status": log.status,
                        "output": log.output,
                        "tick_time": log.tick_time.isoformat() if log.tick_time else None,
                    }) + "\n"

            snapshot = (run.status, run.final_capital, run.n_trades)
            if snapshot != last_snapshot:
                last_snapshot = snapshot
                yield json.dumps({
                    "type": "progress",
                    "status": run.status,
                    "final_capital": run.final_capital,
                    "n_trades": run.n_trades,
                }) + "\n"

            if run.status in TERMINAL_STATUSES:
                yield json.dumps({"type": "complete", **BacktestRunSerializer(run).data}) + "\n"
                return

            time.sleep(STREAM_POLL_SECONDS)

        yield json.dumps({"type": "timeout"}) + "\n"
