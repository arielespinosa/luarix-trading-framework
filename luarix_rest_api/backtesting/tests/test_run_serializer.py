"""`BacktestRunCreateSerializer.validate()` -- el timeframe recibido debe
coincidir con un nodo `on-candle` REAL del grafo de la estrategia, o se
rechaza con un error claro. Antes de esto, un timeframe elegido a mano sin
relación con el grafo dejaba `PaperBacktestRunner.run()` con una lista de
`trigger_nodes` VACÍA -- el backtest corría sin disparar nada, en
silencio (ver el plan)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import serializers

from backtesting.models import BacktestRun, BacktestRunStatus
from backtesting.serializers.run import BacktestRunCreateSerializer
from brokers.models import Broker, BrokerAccount
from core.choices import TimeframeChoices
from core.models import Instrument
from strategies.models import Strategy
from workflows.models import WorkflowGraph
from workflows.models.catalog import NodeDefinition


class BacktestRunCreateSerializerTimeframeValidationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="run-serializer-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Run Serializer Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Run Serializer Test Graph")
        broker, _ = Broker.objects.get_or_create(code="PAPER", defaults={"label": "Paper"})
        self.account, _ = BrokerAccount.objects.get_or_create(
            owner=self.user, broker=broker, name="run-serializer-test-account",
        )

    def _add_on_candle_node(self, timeframe: str, client_id: str = "on-candle-1"):
        on_candle_type = NodeDefinition.objects.get(pk="on-candle")
        self.graph.nodes.create(
            client_id=client_id, type=on_candle_type, config={"timeframe": timeframe},
        )

    def _attrs(self, timeframe: str) -> dict:
        return {
            "strategy": self.strategy,
            "data_source_account": self.account,
            "symbol": self.instrument,
            "timeframe": timeframe,
            "initial_capital": 1000.0,
            "start_time": timezone.now(),
        }

    def test_matching_timeframe_passes_validation(self):
        self._add_on_candle_node(TimeframeChoices.H4)
        serializer = BacktestRunCreateSerializer()
        validated = serializer.validate(self._attrs(TimeframeChoices.H4))
        self.assertEqual(validated["timeframe"], TimeframeChoices.H4)

    def test_mismatched_timeframe_is_rejected(self):
        self._add_on_candle_node(TimeframeChoices.H4)
        serializer = BacktestRunCreateSerializer()
        with self.assertRaises(serializers.ValidationError) as ctx:
            serializer.validate(self._attrs(TimeframeChoices.H1))
        message = str(ctx.exception.detail["timeframe"])
        self.assertIn("On Candle", message)
        self.assertIn(TimeframeChoices.H4, message)

    def test_no_on_candle_node_rejects_any_timeframe(self):
        serializer = BacktestRunCreateSerializer()
        with self.assertRaises(serializers.ValidationError) as ctx:
            serializer.validate(self._attrs(TimeframeChoices.H4))
        self.assertIn("ninguno", str(ctx.exception.detail["timeframe"]))

    def test_multiple_on_candle_nodes_accepts_either_real_timeframe(self):
        self._add_on_candle_node(TimeframeChoices.H4, client_id="on-candle-1")
        self._add_on_candle_node(TimeframeChoices.D1, client_id="on-candle-2")
        serializer = BacktestRunCreateSerializer()
        self.assertEqual(serializer.validate(self._attrs(TimeframeChoices.H4))["timeframe"], TimeframeChoices.H4)
        self.assertEqual(serializer.validate(self._attrs(TimeframeChoices.D1))["timeframe"], TimeframeChoices.D1)


class BacktestRunCreateSerializerActiveRunGuardTests(TestCase):
    """Sin este guard, cada clic en "Start" encola otro backtest aunque el
    anterior siga vivo -- con un worker `--pool=solo` eso apila una cola
    que deja el lanzamiento nuevo mostrando "Compilando..." sin avanzar
    nunca, indistinguible de una corrida realmente colgada (incidente real
    que motivó esto, ver staleness.py)."""

    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="run-serializer-guard-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Run Serializer Guard Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Run Serializer Guard Test Graph")
        on_candle_type = NodeDefinition.objects.get(pk="on-candle")
        self.graph.nodes.create(client_id="on-candle-1", type=on_candle_type, config={"timeframe": TimeframeChoices.H4})
        broker, _ = Broker.objects.get_or_create(code="PAPER", defaults={"label": "Paper"})
        self.account, _ = BrokerAccount.objects.get_or_create(
            owner=self.user, broker=broker, name="run-serializer-guard-test-account",
        )

    def _attrs(self) -> dict:
        return {
            "strategy": self.strategy,
            "data_source_account": self.account,
            "symbol": self.instrument,
            "timeframe": TimeframeChoices.H4,
            "initial_capital": 1000.0,
            "start_time": timezone.now(),
        }

    def _existing_run(self, status: str) -> BacktestRun:
        return BacktestRun.objects.create(
            owner=self.user, strategy=self.strategy, data_source_account=self.account, symbol=self.instrument,
            timeframe=TimeframeChoices.H4, initial_capital=1000.0, start_time=timezone.now(), status=status,
        )

    def test_rejects_launch_while_a_run_is_pending(self):
        run = self._existing_run(BacktestRunStatus.PENDING)
        serializer = BacktestRunCreateSerializer()
        with self.assertRaises(serializers.ValidationError) as ctx:
            serializer.validate(self._attrs())
        message = str(ctx.exception.detail["strategy"])
        self.assertIn(str(run.pk), message)

    def test_rejects_launch_while_a_run_is_running(self):
        self._existing_run(BacktestRunStatus.RUNNING)
        serializer = BacktestRunCreateSerializer()
        with self.assertRaises(serializers.ValidationError):
            serializer.validate(self._attrs())

    def test_allows_launch_when_previous_run_already_completed(self):
        self._existing_run(BacktestRunStatus.COMPLETED)
        serializer = BacktestRunCreateSerializer()
        validated = serializer.validate(self._attrs())
        self.assertEqual(validated["timeframe"], TimeframeChoices.H4)

    def test_allows_launch_when_previous_run_is_stale(self):
        from datetime import timedelta

        from backtesting.execution.staleness import STALE_AFTER

        run = self._existing_run(BacktestRunStatus.RUNNING)
        BacktestRun.objects.filter(pk=run.pk).update(updated_at=timezone.now() - STALE_AFTER - timedelta(minutes=1))

        serializer = BacktestRunCreateSerializer()
        validated = serializer.validate(self._attrs())

        self.assertEqual(validated["timeframe"], TimeframeChoices.H4)
        run.refresh_from_db()
        self.assertEqual(run.status, BacktestRunStatus.FAILED)
