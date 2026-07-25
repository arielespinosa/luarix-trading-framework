import datetime as dt
from unittest import TestCase
from unittest.mock import MagicMock, patch

import pandas as pd
from django.utils.dateparse import parse_datetime

from marketdata.viewsets.candle import CandleViewSet

UTC = dt.timezone.utc
_START = "2020-01-01T00:00:00Z"
_END = "2020-06-30T00:00:00Z"


def _fake_synthetic_df() -> pd.DataFrame:
    return pd.DataFrame([{
        "date": dt.datetime(2020, 1, 1, tzinfo=UTC), "open": 100.0, "high": 120.0, "low": 90.0,
        "close": 110.0, "volume": 5.0, "close_time": dt.datetime(2020, 6, 30, 23, 59, 59, tzinfo=UTC),
    }])


def _make_request(interval: str) -> MagicMock:
    request = MagicMock()
    request.query_params = {
        "symbol": "BTCUSDT", "interval": interval,
        "start": _START, "end": _END, "broker_account": "1",
    }
    return request


class CandleViewSetSyntheticTimeframeTests(TestCase):
    """`CandleViewSet.list` -- el endpoint REST que el frontend usa para el
    chart -- debe construir 3M/6M/12M vía `get_or_build_history` en vez de
    leer `Candle` directo, y solo avisar (`notices`) cuando de verdad hubo
    que construir algo (ver el plan)."""

    def test_synthetic_interval_returns_notices_when_construction_happened(self):
        view = CandleViewSet()
        request = _make_request("6M")
        account = MagicMock(broker_id="BINANCE")
        constructed = [dt.datetime(2020, 1, 1, tzinfo=UTC)]

        with patch("marketdata.viewsets.candle.get_object_or_404", return_value=account), \
             patch("marketdata.viewsets.candle.ensure_coverage") as mock_ensure, \
             patch("marketdata.viewsets.candle.get_or_build_history", return_value=(_fake_synthetic_df(), constructed)) as mock_build:
            response = view.list(request)

        mock_ensure.assert_called_once()
        mock_build.assert_called_once_with("binance", "BTCUSDT", "6M", parse_datetime(_START), parse_datetime(_END))
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["data"][0]["close"], 110.0)
        self.assertIn("notices", response.data)
        self.assertEqual(len(response.data["notices"]), 1)
        notice = response.data["notices"][0]
        self.assertEqual(notice["level"], "info")
        self.assertIn("6M", notice["message"])
        self.assertIn("BTCUSDT", notice["message"])

    def test_synthetic_interval_omits_notices_when_everything_was_cached(self):
        view = CandleViewSet()
        request = _make_request("12M")
        account = MagicMock(broker_id="BINANCE")

        with patch("marketdata.viewsets.candle.get_object_or_404", return_value=account), \
             patch("marketdata.viewsets.candle.ensure_coverage"), \
             patch("marketdata.viewsets.candle.get_or_build_history", return_value=(_fake_synthetic_df(), [])):
            response = view.list(request)

        self.assertNotIn("notices", response.data)

    def test_paper_broker_account_passes_no_provider(self):
        view = CandleViewSet()
        request = _make_request("3M")
        account = MagicMock(broker_id="PAPER")

        with patch("marketdata.viewsets.candle.get_object_or_404", return_value=account), \
             patch("marketdata.viewsets.candle.ensure_coverage"), \
             patch("marketdata.viewsets.candle.get_or_build_history", return_value=(_fake_synthetic_df(), [])) as mock_build:
            view.list(request)

        self.assertIsNone(mock_build.call_args.args[0])

    def test_real_interval_never_calls_get_or_build_history(self):
        view = CandleViewSet()
        request = _make_request("4h")
        account = MagicMock(broker_id="BINANCE")

        with patch("marketdata.viewsets.candle.get_object_or_404", return_value=account), \
             patch("marketdata.viewsets.candle.ensure_coverage"), \
             patch("marketdata.viewsets.candle.get_or_build_history") as mock_build, \
             patch("marketdata.viewsets.candle.Candle") as mock_candle:
            mock_candle.objects.filter.return_value.order_by.return_value = []
            response = view.list(request)

        mock_build.assert_not_called()
        self.assertNotIn("notices", response.data)
