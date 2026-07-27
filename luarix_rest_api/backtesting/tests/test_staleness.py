"""`backtesting/execution/staleness.py` -- detección de BacktestRuns
abandonados (worker de Celery reiniciado a mitad de una corrida) y el
guard que evita lanzar un backtest nuevo mientras uno de verdad vivo sigue
activo. Ver el incidente real que motivó esto: dos runs quedaron
PENDING/RUNNING para siempre cuando el worker se reinició, bloqueando
cualquier lanzamiento nuevo para la misma estrategia."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from backtesting.execution.staleness import (
    STALE_AFTER,
    active_run_for_strategy,
    is_stale,
    reap,
    reap_all_stale_runs,
)
from backtesting.models import BacktestRun, BacktestRunStatus
from brokers.models import Broker, BrokerAccount
from core.choices import TimeframeChoices
from core.models import Instrument
from strategies.models import Strategy
from workflows.models import NodeExecutionLog, WorkflowGraph
from workflows.models.catalog import NodeDefinition
from workflows.models.execution import WorkflowRun, WorkflowRunMode, WorkflowRunStatus


class StalenessTestsBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="staleness-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Staleness Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Staleness Test Graph")
        broker, _ = Broker.objects.get_or_create(code="PAPER", defaults={"label": "Paper"})
        self.account, _ = BrokerAccount.objects.get_or_create(
            owner=self.user, broker=broker, name="staleness-test-account",
        )

    def _make_run(self, status=BacktestRunStatus.RUNNING, workflow_run=None) -> BacktestRun:
        return BacktestRun.objects.create(
            owner=self.user, strategy=self.strategy, workflow_run=workflow_run, data_source_account=self.account,
            symbol=self.instrument, timeframe=TimeframeChoices.H4, initial_capital=1000.0,
            start_time=timezone.now(), status=status,
        )

    def _make_workflow_run(self) -> WorkflowRun:
        return WorkflowRun.objects.create(
            graph=self.graph, run_mode=WorkflowRunMode.BACKTEST,
            status=WorkflowRunStatus.RUNNING, started_at=timezone.now(),
        )

    def _log_node_activity(self, workflow_run: WorkflowRun, executed_at) -> None:
        on_start_type = NodeDefinition.objects.get(pk="on-start")
        node = self.graph.nodes.create(client_id=f"n-{workflow_run.pk}", type=on_start_type)
        log = NodeExecutionLog.objects.create(run=workflow_run, node=node, status="success")
        NodeExecutionLog.objects.filter(pk=log.pk).update(executed_at=executed_at)


class IsStaleTests(StalenessTestsBase):
    def test_no_workflow_run_falls_back_to_updated_at(self):
        run = self._make_run()
        BacktestRun.objects.filter(pk=run.pk).update(updated_at=timezone.now() - STALE_AFTER - timedelta(minutes=1))
        run.refresh_from_db()
        self.assertTrue(is_stale(run))

    def test_no_workflow_run_recent_updated_at_is_not_stale(self):
        run = self._make_run()
        self.assertFalse(is_stale(run))

    def test_recent_node_log_activity_is_not_stale_even_if_updated_at_is_old(self):
        """El caso real que rompía usar `updated_at`: una corrida lenta pero
        viva, cuya fila no se vuelve a tocar durante todo el loop de ticks
        (`_send_progress` solo transmite por WebSocket)."""
        wr = self._make_workflow_run()
        run = self._make_run(workflow_run=wr)
        BacktestRun.objects.filter(pk=run.pk).update(updated_at=timezone.now() - STALE_AFTER - timedelta(minutes=10))
        run.refresh_from_db()
        self._log_node_activity(wr, timezone.now() - timedelta(seconds=5))
        self.assertFalse(is_stale(run))

    def test_old_node_log_activity_is_stale(self):
        wr = self._make_workflow_run()
        run = self._make_run(workflow_run=wr)
        self._log_node_activity(wr, timezone.now() - STALE_AFTER - timedelta(minutes=1))
        self.assertTrue(is_stale(run))


class ReapTests(StalenessTestsBase):
    def test_reap_marks_failed_and_appends_log(self):
        run = self._make_run()
        reap(run)
        run.refresh_from_db()
        self.assertEqual(run.status, BacktestRunStatus.FAILED)
        self.assertIn("abandonado", run.logs[-1]["message"])


class ActiveRunForStrategyTests(StalenessTestsBase):
    def test_no_active_run_returns_none(self):
        self.assertIsNone(active_run_for_strategy(self.strategy))

    def test_fresh_active_run_is_returned(self):
        run = self._make_run(status=BacktestRunStatus.PENDING)
        found = active_run_for_strategy(self.strategy)
        self.assertEqual(found.pk, run.pk)

    def test_stale_active_run_is_reaped_and_none_is_returned(self):
        run = self._make_run(status=BacktestRunStatus.RUNNING)
        BacktestRun.objects.filter(pk=run.pk).update(updated_at=timezone.now() - STALE_AFTER - timedelta(minutes=1))
        self.assertIsNone(active_run_for_strategy(self.strategy))
        run.refresh_from_db()
        self.assertEqual(run.status, BacktestRunStatus.FAILED)

    def test_completed_run_does_not_block_a_new_launch(self):
        self._make_run(status=BacktestRunStatus.COMPLETED)
        self.assertIsNone(active_run_for_strategy(self.strategy))


class ReapAllStaleRunsTests(StalenessTestsBase):
    def test_only_stale_runs_are_reaped(self):
        fresh = self._make_run(status=BacktestRunStatus.RUNNING)
        stale = self._make_run(status=BacktestRunStatus.PENDING)
        BacktestRun.objects.filter(pk=stale.pk).update(updated_at=timezone.now() - STALE_AFTER - timedelta(minutes=1))

        reaped_count = reap_all_stale_runs()

        self.assertEqual(reaped_count, 1)
        fresh.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual(fresh.status, BacktestRunStatus.RUNNING)
        self.assertEqual(stale.status, BacktestRunStatus.FAILED)
