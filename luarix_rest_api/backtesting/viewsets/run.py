import json
import threading
import time

from django.http import StreamingHttpResponse
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from backtesting.execution.paper_runner import PaperBacktestRunner
from backtesting.models import BacktestRun, BacktestRunStatus
from backtesting.serializers import BacktestRunCreateSerializer, BacktestRunSerializer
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

    def perform_create(self, serializer):
        run = serializer.save(owner=self.request.user, status=BacktestRunStatus.PENDING)
        # No hay worker Celery/Redis corriendo todavía en este entorno — se
        # lanza en un hilo daemon para que "lanzar backtest" sea demostrable
        # ya. Cuando Redis/Celery estén configurados, cambiar por
        # run_backtest_task.delay(run.id).
        thread = threading.Thread(target=PaperBacktestRunner(run).run, daemon=True)
        thread.start()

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
