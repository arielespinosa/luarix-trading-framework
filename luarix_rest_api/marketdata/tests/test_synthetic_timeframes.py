import datetime as dt
from unittest import TestCase
from unittest.mock import MagicMock, patch

from marketdata.synthetic_timeframes import (
    _period_end_exclusive,
    _period_start,
    get_or_build_history,
    is_synthetic_timeframe,
    resample_periods,
)

UTC = dt.timezone.utc


class IsSyntheticTimeframeTests(TestCase):
    def test_recognizes_the_three_synthetic_timeframes(self):
        self.assertTrue(is_synthetic_timeframe("3M"))
        self.assertTrue(is_synthetic_timeframe("6M"))
        self.assertTrue(is_synthetic_timeframe("12M"))

    def test_real_timeframes_are_not_synthetic(self):
        for timeframe in ("1m", "4h", "1d", "1w", "1M"):
            self.assertFalse(is_synthetic_timeframe(timeframe))


class PeriodStartTests(TestCase):
    """Anclado a CALENDARIO (siempre Enero), no al mes de la fecha dada --
    deliberadamente distinto del ancla "al timestamp real de start" que usa
    `coverage.py::expected_candle_count` para "1M" (son preguntas
    distintas, ver el docstring del módulo)."""

    def test_quarter_boundary_for_an_odd_date(self):
        value = dt.datetime(2026, 5, 15, 9, 30, tzinfo=UTC)  # Mayo -> Q2 (Abr-Jun)
        self.assertEqual(_period_start(value, 3), dt.datetime(2026, 4, 1, tzinfo=UTC))

    def test_half_year_boundary(self):
        value = dt.datetime(2026, 10, 3, tzinfo=UTC)  # Oct -> H2 (Jul-Dic)
        self.assertEqual(_period_start(value, 6), dt.datetime(2026, 7, 1, tzinfo=UTC))

    def test_year_boundary(self):
        value = dt.datetime(2026, 11, 30, tzinfo=UTC)
        self.assertEqual(_period_start(value, 12), dt.datetime(2026, 1, 1, tzinfo=UTC))

    def test_value_exactly_at_a_boundary_is_idempotent(self):
        value = dt.datetime(2026, 7, 1, tzinfo=UTC)
        self.assertEqual(_period_start(value, 3), value)


class PeriodEndExclusiveTests(TestCase):
    def test_quarter_end_is_next_quarter_start(self):
        self.assertEqual(
            _period_end_exclusive(dt.datetime(2026, 4, 1, tzinfo=UTC), 3),
            dt.datetime(2026, 7, 1, tzinfo=UTC),
        )

    def test_year_end_rolls_over_to_next_year(self):
        self.assertEqual(
            _period_end_exclusive(dt.datetime(2026, 1, 1, tzinfo=UTC), 12),
            dt.datetime(2027, 1, 1, tzinfo=UTC),
        )


def _monthly_row(date: dt.datetime, open_: float, high: float, low: float, close: float, volume: float) -> dict:
    return {
        "date": date, "open": open_, "high": high, "low": low, "close": close,
        "volume": volume, "close_time": date + dt.timedelta(days=27),
    }


class ResamplePeriodsTests(TestCase):
    def test_aggregates_open_high_low_close_volume_correctly(self):
        rows = [
            _monthly_row(dt.datetime(2026, 1, 1, tzinfo=UTC), 100, 120, 90, 110, 5),
            _monthly_row(dt.datetime(2026, 2, 1, tzinfo=UTC), 110, 130, 95, 105, 7),
            _monthly_row(dt.datetime(2026, 3, 1, tzinfo=UTC), 105, 125, 80, 115, 3),
        ]
        result = resample_periods(rows, 3)

        self.assertEqual(len(result), 1)
        candle = result[0]
        self.assertEqual(candle["date"], dt.datetime(2026, 1, 1, tzinfo=UTC))
        self.assertEqual(candle["open"], 100)  # primer mes
        self.assertEqual(candle["high"], 130)  # máximo de los 3
        self.assertEqual(candle["low"], 80)  # mínimo de los 3
        self.assertEqual(candle["close"], 115)  # último mes
        self.assertEqual(candle["volume"], 15)  # suma
        self.assertEqual(candle["close_time"], rows[-1]["close_time"])

    def test_period_with_no_rows_is_omitted_not_synthesized_empty(self):
        rows = [_monthly_row(dt.datetime(2026, 1, 1, tzinfo=UTC), 100, 100, 100, 100, 1)]
        result = resample_periods(rows, 3)
        # Solo Q1 2026 en el resultado -- Q2 nunca aparece porque no hay
        # ninguna fila de 1M ahí.
        self.assertEqual([r["date"] for r in result], [dt.datetime(2026, 1, 1, tzinfo=UTC)])

    def test_multiple_periods_each_aggregate_independently(self):
        rows = [
            _monthly_row(dt.datetime(2026, 1, 1, tzinfo=UTC), 100, 110, 90, 105, 1),
            _monthly_row(dt.datetime(2026, 4, 1, tzinfo=UTC), 105, 200, 100, 150, 2),
        ]
        result = resample_periods(rows, 3)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["date"], dt.datetime(2026, 1, 1, tzinfo=UTC))
        self.assertEqual(result[1]["date"], dt.datetime(2026, 4, 1, tzinfo=UTC))

    def test_unordered_input_is_handled_correctly(self):
        rows = [
            _monthly_row(dt.datetime(2026, 3, 1, tzinfo=UTC), 115, 125, 80, 90, 3),
            _monthly_row(dt.datetime(2026, 1, 1, tzinfo=UTC), 100, 120, 95, 110, 5),
        ]
        result = resample_periods(rows, 3)
        self.assertEqual(len(result), 1)
        # open = primer MES real (Enero), no el primero en el orden de entrada.
        self.assertEqual(result[0]["open"], 100)
        self.assertEqual(result[0]["close"], 90)


def _candle_row(interval_code: str, time: dt.datetime, close: float, close_time: dt.datetime | None = None) -> dict:
    return {
        "interval_code": interval_code, "time": time, "open": close, "high": close,
        "low": close, "close": close, "volume": 1.0, "close_time": close_time or time,
    }


class GetOrBuildHistoryTests(TestCase):
    def test_single_query_reads_target_and_monthly_together(self):
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            mock_candle.objects.filter.return_value.order_by.return_value.values.return_value = []
            mock_tz.now.return_value = dt.datetime(2026, 1, 1, tzinfo=UTC)
            get_or_build_history(
                "binance", "BTCUSDT", "6M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 12, 31, tzinfo=UTC)
            )

        mock_candle.objects.filter.assert_called_once()
        filters = mock_candle.objects.filter.call_args.kwargs
        self.assertEqual(set(filters["interval_code__in"]), {"6M", "1M"})
        self.assertEqual(filters["provider_symbol"], "binance_btcusdt")

    def test_no_provider_scans_by_symbol_only(self):
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            mock_candle.objects.filter.return_value.order_by.return_value.values.return_value = []
            mock_tz.now.return_value = dt.datetime(2026, 1, 1, tzinfo=UTC)
            get_or_build_history(
                None, "BTCUSDT", "3M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 3, 31, tzinfo=UTC)
            )

        filters = mock_candle.objects.filter.call_args.kwargs
        self.assertNotIn("provider_symbol", filters)
        self.assertEqual(filters["symbol"], "BTCUSDT")

    def test_closed_period_gets_resampled_and_persisted(self):
        monthly = [
            _candle_row("1M", dt.datetime(2020, m, 1, tzinfo=UTC), close=100 + m) for m in range(1, 7)
        ]
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.bulk_upsert_candles") as mock_upsert, \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            mock_candle.objects.filter.return_value.order_by.return_value.values.return_value = monthly
            mock_tz.now.return_value = dt.datetime(2026, 1, 1, tzinfo=UTC)  # muy en el futuro -> período cerrado
            df, constructed = get_or_build_history(
                "binance", "BTCUSDT", "6M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 6, 30, tzinfo=UTC)
            )

        self.assertEqual(len(df), 1)
        self.assertEqual(constructed, [dt.datetime(2020, 1, 1, tzinfo=UTC)])
        mock_upsert.assert_called_once()
        self.assertEqual(mock_upsert.call_args.args[:3], ("binance", "BTCUSDT", "6M"))

    def test_in_progress_period_is_never_persisted(self):
        monthly = [_candle_row("1M", dt.datetime(2026, 1, 1, tzinfo=UTC), close=200)]
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.bulk_upsert_candles") as mock_upsert, \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            mock_candle.objects.filter.return_value.order_by.return_value.values.return_value = monthly
            mock_tz.now.return_value = dt.datetime(2026, 2, 15, tzinfo=UTC)  # todavía dentro del Q1
            df, constructed = get_or_build_history(
                "binance", "BTCUSDT", "3M", dt.datetime(2026, 1, 1, tzinfo=UTC), dt.datetime(2026, 2, 15, tzinfo=UTC)
            )

        self.assertEqual(constructed, [dt.datetime(2026, 1, 1, tzinfo=UTC)])
        mock_upsert.assert_not_called()

    def test_already_cached_period_is_served_without_recomputing_or_persisting(self):
        cached = [_candle_row("6M", dt.datetime(2020, 1, 1, tzinfo=UTC), close=150, close_time=dt.datetime(2020, 6, 30, tzinfo=UTC))]
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.bulk_upsert_candles") as mock_upsert, \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            mock_candle.objects.filter.return_value.order_by.return_value.values.return_value = cached
            mock_tz.now.return_value = dt.datetime(2026, 1, 1, tzinfo=UTC)
            df, constructed = get_or_build_history(
                "binance", "BTCUSDT", "6M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 6, 30, tzinfo=UTC)
            )

        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]["close"], 150)
        self.assertEqual(constructed, [])
        mock_upsert.assert_not_called()

    def test_no_provider_never_persists_even_when_a_period_closed(self):
        monthly = [_candle_row("1M", dt.datetime(2020, m, 1, tzinfo=UTC), close=100 + m) for m in range(1, 4)]
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.bulk_upsert_candles") as mock_upsert, \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            # provider=None goes through dedupe_candles_by_time's extra
            # .distinct() hop (order_by -> distinct -> values), unlike the
            # real-provider path (order_by -> values) the other tests here mock.
            mock_candle.objects.filter.return_value.order_by.return_value.distinct.return_value.values.return_value = monthly
            mock_tz.now.return_value = dt.datetime(2026, 1, 1, tzinfo=UTC)
            df, constructed = get_or_build_history(
                None, "BTCUSDT", "3M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 3, 31, tzinfo=UTC)
            )

        self.assertEqual(constructed, [dt.datetime(2020, 1, 1, tzinfo=UTC)])
        mock_upsert.assert_not_called()

    def test_result_is_trimmed_to_the_requested_range_not_the_padded_query_range(self):
        # Pide solo Feb-Mar (dentro de Q1) -- la query interna se expande al
        # trimestre completo para poder resamplear Q1, pero el resultado
        # final debe seguir acotado a lo pedido.
        monthly = [_candle_row("1M", dt.datetime(2020, m, 1, tzinfo=UTC), close=100 + m) for m in range(1, 4)]
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle, \
             patch("marketdata.synthetic_timeframes.bulk_upsert_candles"), \
             patch("marketdata.synthetic_timeframes.dj_timezone") as mock_tz:
            mock_candle.objects.filter.return_value.order_by.return_value.values.return_value = monthly
            mock_tz.now.return_value = dt.datetime(2026, 1, 1, tzinfo=UTC)
            df, _ = get_or_build_history(
                "binance", "BTCUSDT", "3M", dt.datetime(2020, 2, 1, tzinfo=UTC), dt.datetime(2020, 3, 31, tzinfo=UTC)
            )

        # El único período (Q1 2020, date=Jan 1) queda FUERA del rango
        # pedido (Feb-Mar) -- no debe aparecer en el resultado recortado.
        self.assertEqual(len(df), 0)

    def test_start_after_end_returns_empty_without_querying(self):
        with patch("marketdata.synthetic_timeframes.Candle") as mock_candle:
            df, constructed = get_or_build_history(
                "binance", "BTCUSDT", "3M", dt.datetime(2020, 6, 1, tzinfo=UTC), dt.datetime(2020, 1, 1, tzinfo=UTC)
            )

        self.assertEqual(len(df), 0)
        self.assertEqual(constructed, [])
        mock_candle.objects.filter.assert_not_called()


class ServicesDelegationTests(TestCase):
    """`marketdata/services.py` delega a `get_or_build_history`/recursa a
    "1M" para las 3 temporalidades sintéticas -- nunca llega al camino real
    (broker/Candle directo) con "3M"/"6M"/"12M" como valor literal."""

    def test_get_history_delegates_to_get_or_build_history(self):
        from marketdata.services import get_history

        fake_df = MagicMock(name="fake_df")
        with patch("marketdata.synthetic_timeframes.get_or_build_history", return_value=(fake_df, [])) as mock_build:
            result = get_history(
                "BTCUSDT", "6M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 6, 30, tzinfo=UTC), provider="binance"
            )

        mock_build.assert_called_once_with(
            "binance", "BTCUSDT", "6M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 6, 30, tzinfo=UTC)
        )
        self.assertIs(result, fake_df)

    def test_get_recent_history_translates_limit_into_a_padded_range(self):
        from marketdata.services import get_recent_history

        fake_df = MagicMock(name="fake_df")
        fake_df.tail.return_value.reset_index.return_value = "trimmed"
        with patch("marketdata.synthetic_timeframes.get_or_build_history", return_value=(fake_df, [])) as mock_build:
            result = get_recent_history(
                "BTCUSDT", "12M", upto=dt.datetime(2026, 1, 1, tzinfo=UTC), limit=5, provider="binance"
            )

        self.assertEqual(result, "trimmed")
        mock_build.assert_called_once()
        args = mock_build.call_args.args
        self.assertEqual(args[0], "binance")
        self.assertEqual(args[1], "BTCUSDT")
        self.assertEqual(args[2], "12M")
        # start debe quedar bastante antes de upto -- 6 períodos de 12 meses
        # (limit + 1) hacia atrás, exactamente 2020-01-01.
        self.assertLessEqual(args[3], dt.datetime(2020, 1, 1, tzinfo=UTC))
        self.assertGreater(args[3], dt.datetime(2019, 1, 1, tzinfo=UTC))
        fake_df.tail.assert_called_once_with(5)

    def test_ensure_coverage_redirects_to_1M_for_synthetic_timeframes(self):
        # `ensure_coverage` se re-llama a sí misma por nombre -- mockearla
        # directamente confundiría la llamada externa con la recursiva
        # (self-recursion + `wraps` no distingue una de otra). En cambio,
        # se deja correr la función REAL y se observa la dependencia hoja
        # (`Candle`, usada por la rama no-sintética de la llamada recursiva)
        # para confirmar que el intervalo que efectivamente llega ahí es
        # "1M", nunca "6M" -- prueba indirecta pero inequívoca de la
        # redirección.
        from marketdata.services import ensure_coverage

        account = MagicMock(broker_id="BINANCE")
        with patch("marketdata.services.Candle") as mock_candle, \
             patch("marketdata.services.instantiate_broker") as mock_instantiate:
            mock_candle.objects.filter.return_value.values_list.return_value = []
            mock_instantiate.return_value.market_data_provider.get_historical_candles.return_value = None
            ensure_coverage(
                account, "BTCUSDT", "6M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 1, 31, tzinfo=UTC)
            )

        mock_candle.objects.filter.assert_called_once()
        self.assertEqual(mock_candle.objects.filter.call_args.kwargs["interval_code"], "1M")


class CoverageDelegationTests(TestCase):
    """`marketdata/coverage.py` (usado por `compile_strategy`) delega igual
    a "1M" para las 3 temporalidades sintéticas. Mismo criterio que
    `ServicesDelegationTests` arriba -- ambas funciones se re-llaman a sí
    mismas, así que se deja correr la real y se observa la dependencia hoja
    en vez de mockear la función contra sí misma."""

    def test_has_complete_coverage_delegates_to_1M(self):
        from marketdata.coverage import has_complete_coverage

        with patch("marketdata.coverage.Candle") as mock_candle:
            mock_candle.objects.filter.return_value.count.return_value = 999999  # generosamente "completo"
            result = has_complete_coverage(
                "binance", "BTCUSDT", "12M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 12, 31, tzinfo=UTC)
            )

        self.assertTrue(result)
        mock_candle.objects.filter.assert_called_once()
        self.assertEqual(mock_candle.objects.filter.call_args.kwargs["interval_code"], "1M")

    def test_ensure_full_coverage_delegates_to_1M(self):
        from marketdata.coverage import ensure_full_coverage

        account = MagicMock(broker_id="BINANCE")
        with patch("marketdata.coverage.has_complete_coverage", return_value=True) as mock_has_coverage:
            ensure_full_coverage(
                account, "BTCUSDT", "3M", dt.datetime(2020, 1, 1, tzinfo=UTC), dt.datetime(2020, 3, 31, tzinfo=UTC)
            )

        mock_has_coverage.assert_called_once()
        self.assertEqual(mock_has_coverage.call_args.args[2], "1M")
