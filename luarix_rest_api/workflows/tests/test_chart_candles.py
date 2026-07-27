from unittest.mock import MagicMock, patch

import pandas as pd
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Instrument
from strategies.models import Strategy
from workflows.execution.compile import CandleNeed
from workflows.models import NodeDefinition, WorkflowGraph, WorkflowNode
from workflows.viewsets.node_execution import WorkflowChartCandlesView

"""`WorkflowChartCandlesView` -- "Initialize chart": trae las velas de TODOS
los timeframes que el grafo necesita, reusando `enumerate_candle_needs`
(la misma enumeración que ya usa `compile_strategy`), sin validar ni
ejecutar nada. Estas pruebas mockean `enumerate_candle_needs` directamente
(su propio comportamiento de enumeración ya está cubierto por
`test_compile.py`) para poder controlar exactamente qué `CandleNeed`s ve la
vista."""


def _stub_df():
    return pd.DataFrame([
        {"date": "2024-01-01T00:00:00Z", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1, "close_time": "2024-01-01T00:59:59Z"},
    ])


class WorkflowChartCandlesViewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user, _ = User.objects.get_or_create(username="chart-candles-test-user", defaults={"password": "x"})
        self.instrument, _ = Instrument.objects.get_or_create(symbol="BTCUSDT")
        self.strategy = Strategy.objects.create(
            owner=self.user, name="Chart Candles Test Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        self.graph = WorkflowGraph.objects.create(strategy=self.strategy, name="Chart Candles Test Graph")

    def _post(self, needs):
        view = WorkflowChartCandlesView()
        view.request = type("Req", (), {"user": self.user, "data": {}})()
        with patch("workflows.viewsets.node_execution.enumerate_candle_needs", return_value=needs), \
             patch("workflows.viewsets.node_execution.has_complete_coverage", return_value=True), \
             patch("workflows.viewsets.node_execution.ensure_full_coverage") as mock_ensure, \
             patch("workflows.viewsets.node_execution.get_history", return_value=_stub_df()) as mock_get_history:
            response = view.post(view.request, strategy_id=self.strategy.pk)
        return response, mock_ensure, mock_get_history

    def test_returns_one_series_per_real_broker_need(self):
        account = MagicMock(broker_id="BINANCE")
        needs = [
            CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="4h", broker_account=account),
            CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="1h", broker_account=account),
        ]
        response, _, _ = self._post(needs)

        self.assertEqual(response.status_code, 200)
        timeframes = {s["timeframe"] for s in response.data["series"]}
        self.assertEqual(timeframes, {"4h", "1h"})

    def test_needs_without_a_real_broker_are_skipped_silently(self):
        """Ni `None` (Get Candles sin broker de datos elegido todavía) ni un
        PaperBroker (sin datos propios) deben producir un error -- no hay de
        dónde traer esas velas, pero pedir inicializar un grafo incompleto
        no es un error del usuario."""
        paper_account = MagicMock(broker_id="PAPER")
        needs = [
            CandleNeed(provider=None, symbol="BTCUSDT", timeframe="4h", broker_account=None),
            CandleNeed(provider=None, symbol="BTCUSDT", timeframe="1h", broker_account=paper_account),
        ]
        response, mock_ensure, mock_get_history = self._post(needs)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["series"], [])
        mock_ensure.assert_not_called()
        mock_get_history.assert_not_called()

    def test_incomplete_coverage_triggers_ensure_full_coverage(self):
        account = MagicMock(broker_id="BINANCE")
        needs = [CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="4h", broker_account=account)]
        view = WorkflowChartCandlesView()
        view.request = type("Req", (), {"user": self.user, "data": {}})()
        with patch("workflows.viewsets.node_execution.enumerate_candle_needs", return_value=needs), \
             patch("workflows.viewsets.node_execution.has_complete_coverage", return_value=False), \
             patch("workflows.viewsets.node_execution.ensure_full_coverage") as mock_ensure, \
             patch("workflows.viewsets.node_execution.get_history", return_value=_stub_df()):
            response = view.post(view.request, strategy_id=self.strategy.pk)

        self.assertEqual(response.status_code, 200)
        mock_ensure.assert_called_once()

    def test_no_saved_graph_returns_422(self):
        strategy = Strategy.objects.create(
            owner=self.user, name="No Graph Strategy", symbol=self.instrument,
            capital=1000.0, start=timezone.now(),
        )
        view = WorkflowChartCandlesView()
        view.request = type("Req", (), {"user": self.user, "data": {}})()
        response = view.post(view.request, strategy_id=strategy.pk)
        self.assertEqual(response.status_code, 422)
