import datetime as dt
from unittest import TestCase
from unittest.mock import MagicMock, patch

from marketdata.coverage import (
    candles_duration,
    ensure_full_coverage,
    expected_candle_count,
    has_complete_coverage,
    last_closed_candle_open,
    last_closed_period_end,
)

UTC = dt.timezone.utc


class ExpectedCandleCountTests(TestCase):
    """Anclado al timestamp REAL de `start` (no a un límite de calendario
    tipo domingo/1ro-de-mes) -- corrección explícita del usuario tras la
    primera implementación, ver el plan."""

    def test_fixed_duration_timeframe_anchored_at_odd_start_time(self):
        # start=04:30 (no alineado a la hora) -- espera velas en 04:30,
        # 05:30, ..., 10:30 -- 7 velas, no una grilla canónica :00.
        start = dt.datetime(2000, 1, 1, 4, 30, tzinfo=UTC)
        end = dt.datetime(2000, 1, 1, 10, 30, tzinfo=UTC)
        self.assertEqual(expected_candle_count("1h", start, end), 7)

    def test_leap_year_day_count_is_correct(self):
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 3, 1, tzinfo=UTC)  # 2024 is a leap year
        self.assertEqual(expected_candle_count("1d", start, end), 31 + 29 + 1)

    def test_non_leap_year_day_count_is_correct(self):
        start = dt.datetime(2023, 1, 1, tzinfo=UTC)
        end = dt.datetime(2023, 3, 1, tzinfo=UTC)
        self.assertEqual(expected_candle_count("1d", start, end), 31 + 28 + 1)

    def test_one_week_is_fixed_duration_not_calendar_anchored(self):
        # A Wednesday start -- must NOT snap to the nearest Sunday.
        start = dt.datetime(2024, 1, 3, 15, 0, tzinfo=UTC)
        end = start + dt.timedelta(weeks=3)
        self.assertEqual(expected_candle_count("1w", start, end), 4)

    def test_one_month_preserves_day_and_time_of_start(self):
        start = dt.datetime(2024, 1, 15, 9, 0, tzinfo=UTC)
        end = dt.datetime(2024, 4, 15, 9, 0, tzinfo=UTC)
        self.assertEqual(expected_candle_count("1M", start, end), 4)  # Jan15,Feb15,Mar15,Apr15

    def test_one_month_clamps_end_of_month_overflow(self):
        # Jan 31 -> Feb 29 (2024 leap) -> Mar 29 -> Apr 29 -- all <= Apr 30.
        start = dt.datetime(2024, 1, 31, tzinfo=UTC)
        end = dt.datetime(2024, 4, 30, tzinfo=UTC)
        self.assertEqual(expected_candle_count("1M", start, end), 4)

    def test_start_after_end_returns_zero(self):
        start = dt.datetime(2024, 1, 2, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, tzinfo=UTC)
        self.assertEqual(expected_candle_count("1h", start, end), 0)


class CandlesDurationTests(TestCase):
    """La operación inversa de `expected_candle_count` -- cuánto hacia
    ATRÁS hay que extender un `start` para cubrir `count` velas de warm-up
    (ver `workflows/execution/warmup.py`/`compile_strategy`)."""

    def test_zero_count_is_zero_duration(self):
        self.assertEqual(candles_duration("1h", 0), dt.timedelta(0))

    def test_negative_count_is_zero_duration(self):
        self.assertEqual(candles_duration("1h", -5), dt.timedelta(0))

    def test_fixed_duration_timeframe(self):
        self.assertEqual(candles_duration("1h", 200), dt.timedelta(hours=200))

    def test_different_fixed_timeframe(self):
        self.assertEqual(candles_duration("4h", 50), dt.timedelta(hours=200))

    def test_one_minute_timeframe(self):
        self.assertEqual(candles_duration("1m", 500), dt.timedelta(minutes=500))

    def test_month1_uses_thirty_day_approximation(self):
        self.assertEqual(candles_duration("1M", 12), dt.timedelta(days=360))

    def test_synthetic_quarter_timeframe_uses_three_months(self):
        self.assertEqual(candles_duration("3M", 4), dt.timedelta(days=30) * 3 * 4)

    def test_synthetic_year_timeframe_uses_twelve_months(self):
        self.assertEqual(candles_duration("12M", 2), dt.timedelta(days=30) * 12 * 2)


class LastClosedPeriodEndTests(TestCase):
    """`now` cae siempre DENTRO de un período todavía en curso -- el fin del
    último período YA CERRADO es, por definición, el mismo instante en que
    empezó el período actual (períodos contiguos, sin huecos). Ancla a
    EPOCH para timeframes de duración fija (coincide con los límites reales
    de vela de cualquier broker: 4h cierra en 00/04/08/12/16/20 UTC)."""

    def test_mid_period_floors_to_period_start_1h(self):
        now = dt.datetime(2026, 7, 27, 14, 37, tzinfo=UTC)
        self.assertEqual(last_closed_period_end("1h", now), dt.datetime(2026, 7, 27, 14, 0, tzinfo=UTC))

    def test_mid_period_floors_to_period_start_4h(self):
        now = dt.datetime(2026, 7, 27, 14, 37, tzinfo=UTC)
        self.assertEqual(last_closed_period_end("4h", now), dt.datetime(2026, 7, 27, 12, 0, tzinfo=UTC))

    def test_mid_period_floors_to_period_start_1d(self):
        now = dt.datetime(2026, 7, 27, 14, 37, tzinfo=UTC)
        self.assertEqual(last_closed_period_end("1d", now), dt.datetime(2026, 7, 27, 0, 0, tzinfo=UTC))

    def test_now_exactly_on_a_boundary_returns_that_same_instant(self):
        # The period starting exactly at `now` hasn't closed either -- its
        # start IS the end of the previous, already-closed period.
        now = dt.datetime(2024, 1, 1, 4, 0, tzinfo=UTC)
        self.assertEqual(last_closed_period_end("4h", now), now)

    def test_month_floors_to_first_of_current_calendar_month(self):
        now = dt.datetime(2026, 7, 27, 14, 37, 5, tzinfo=UTC)
        self.assertEqual(last_closed_period_end("1M", now), dt.datetime(2026, 7, 1, tzinfo=UTC))

    def test_month_on_the_first_still_floors_to_midnight(self):
        now = dt.datetime(2026, 7, 1, 9, 30, tzinfo=UTC)
        self.assertEqual(last_closed_period_end("1M", now), dt.datetime(2026, 7, 1, tzinfo=UTC))


class LastClosedCandleOpenTests(TestCase):
    """El `open_time` de la última vela REALMENTE cerrada -- un período entero
    antes que `last_closed_period_end`.

    La diferencia entre las dos es la que rompía un backtest: el fin del último
    período es, literalmente, el `open_time` de la vela que se está formando
    ahora. Usarlo como tope inclusivo de un rango de `open_time` exigía esa
    vela, y la validación de cobertura respondía "hay N de N+1 esperadas" --
    fallando por pedir el futuro, no por un dato ausente."""

    def test_es_un_periodo_antes_del_fin_de_periodo(self):
        now = dt.datetime(2026, 8, 1, 14, 44, tzinfo=UTC)
        # 12:00 es el open de la vela EN CURSO (12:00-16:00); la última
        # cerrada es la de 08:00, que cerró a las 12:00.
        self.assertEqual(last_closed_period_end("4h", now), dt.datetime(2026, 8, 1, 12, 0, tzinfo=UTC))
        self.assertEqual(last_closed_candle_open("4h", now), dt.datetime(2026, 8, 1, 8, 0, tzinfo=UTC))

    def test_en_el_borde_exacto_tampoco_cuenta_la_que_acaba_de_abrir(self):
        # A las 12:00 en punto, la vela 08:00-12:00 acaba de cerrar y la de
        # 12:00 acaba de abrir. La última cerrada es la de 08:00.
        now = dt.datetime(2026, 8, 1, 12, 0, tzinfo=UTC)
        self.assertEqual(last_closed_candle_open("4h", now), dt.datetime(2026, 8, 1, 8, 0, tzinfo=UTC))

    def test_1h_y_1d(self):
        now = dt.datetime(2026, 8, 1, 14, 44, tzinfo=UTC)
        self.assertEqual(last_closed_candle_open("1h", now), dt.datetime(2026, 8, 1, 13, 0, tzinfo=UTC))
        self.assertEqual(last_closed_candle_open("1d", now), dt.datetime(2026, 7, 31, 0, 0, tzinfo=UTC))

    def test_mensual_retrocede_por_calendario(self):
        # Julio es el último mes COMPLETO; agosto está en curso.
        now = dt.datetime(2026, 8, 1, 9, 30, tzinfo=UTC)
        self.assertEqual(last_closed_candle_open("1M", now), dt.datetime(2026, 7, 1, tzinfo=UTC))

    def test_mensual_a_mitad_de_mes(self):
        now = dt.datetime(2026, 8, 20, 9, 30, tzinfo=UTC)
        self.assertEqual(last_closed_candle_open("1M", now), dt.datetime(2026, 7, 1, tzinfo=UTC))

    def test_mensual_cruzando_el_ano(self):
        now = dt.datetime(2026, 1, 15, tzinfo=UTC)
        self.assertEqual(last_closed_candle_open("1M", now), dt.datetime(2025, 12, 1, tzinfo=UTC))


class HasCompleteCoverageTests(TestCase):
    def test_counts_actual_rows_against_expected_and_filters_by_partition(self):
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, 5, 0, tzinfo=UTC)  # 1h -> 6 expected
        with patch("marketdata.coverage.Candle") as mock_candle:
            mock_candle.objects.filter.return_value.count.return_value = 6
            result = has_complete_coverage("binance", "BTCUSDT", "1h", start, end)

        self.assertTrue(result)
        filters = mock_candle.objects.filter.call_args.kwargs
        self.assertEqual(filters["provider_symbol"], "binance_btcusdt")
        self.assertEqual(filters["interval_code"], "1h")

    def test_missing_rows_reports_incomplete(self):
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, 5, 0, tzinfo=UTC)
        with patch("marketdata.coverage.Candle") as mock_candle:
            mock_candle.objects.filter.return_value.count.return_value = 3
            result = has_complete_coverage("binance", "BTCUSDT", "1h", start, end)

        self.assertFalse(result)

    def test_no_provider_filters_by_symbol_only(self):
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, 1, 0, tzinfo=UTC)
        with patch("marketdata.coverage.Candle") as mock_candle:
            mock_candle.objects.filter.return_value.count.return_value = 2
            has_complete_coverage(None, "BTCUSDT", "1h", start, end)

        filters = mock_candle.objects.filter.call_args.kwargs
        self.assertNotIn("provider_symbol", filters)
        self.assertEqual(filters["symbol"], "BTCUSDT")


class EnsureFullCoverageTests(TestCase):
    def test_already_complete_never_calls_the_broker(self):
        account = MagicMock(broker_id="BINANCE")
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, 5, 0, tzinfo=UTC)
        with patch("marketdata.coverage.has_complete_coverage", return_value=True), \
             patch("marketdata.coverage.instantiate_broker") as mock_instantiate:
            ensure_full_coverage(account, "BTCUSDT", "1h", start, end)

        mock_instantiate.assert_not_called()

    def test_paper_account_is_a_silent_noop(self):
        """No hay de dónde traer datos nuevos para una cuenta PAPER -- mismo
        criterio que `ensure_coverage` ya establecido, `compile_strategy` es
        quien decide si seguir incompleto tras esto es un error."""
        account = MagicMock(broker_id="PAPER")
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, 5, 0, tzinfo=UTC)
        with patch("marketdata.coverage.has_complete_coverage", return_value=False), \
             patch("marketdata.coverage.instantiate_broker") as mock_instantiate:
            ensure_full_coverage(account, "BTCUSDT", "1h", start, end)

        mock_instantiate.assert_not_called()

    def test_incomplete_fetches_the_whole_range_once_and_upserts(self):
        account = MagicMock(broker_id="BINANCE")
        start = dt.datetime(2024, 1, 1, tzinfo=UTC)
        end = dt.datetime(2024, 1, 1, 5, 0, tzinfo=UTC)
        fake_df = MagicMock()
        fake_df.empty = False
        with patch("marketdata.coverage.has_complete_coverage", return_value=False), \
             patch("marketdata.coverage.instantiate_broker") as mock_instantiate, \
             patch("marketdata.coverage.bulk_upsert_candles") as mock_upsert:
            mock_instantiate.return_value.market_data_provider.get_historical_candles.return_value = fake_df
            ensure_full_coverage(account, "BTCUSDT", "1h", start, end)

        # UNA sola llamada por todo el rango -- no una por vela faltante.
        mock_instantiate.return_value.market_data_provider.get_historical_candles.assert_called_once()
        call_kwargs = mock_instantiate.return_value.market_data_provider.get_historical_candles.call_args.kwargs
        self.assertEqual(call_kwargs["start"], start)
        self.assertEqual(call_kwargs["end"], end)
        mock_upsert.assert_called_once_with("binance", "BTCUSDT", "1h", fake_df)


class LastCachedCandleOpenSignatureTests(TestCase):
    """`last_cached_candle_open` acota un backtest a lo que REALMENTE existe.

    No se prueba contra la BD acá (eso ya lo cubren los tests de integración
    de cobertura); lo que se fija es el contrato que usa `compile_strategy`:
    devuelve el `open_time` más reciente sin pasar de `upto`, o `None` si no
    hay ninguna vela."""

    def test_devuelve_none_cuando_no_hay_velas(self):
        from unittest.mock import patch
        from marketdata.coverage import last_cached_candle_open
        with patch("marketdata.coverage.Candle") as fake:
            (fake.objects.filter.return_value.order_by.return_value
                 .values_list.return_value.first.return_value) = None
            self.assertIsNone(last_cached_candle_open("bitunix", "BTCUSDT", "1d",
                                                      dt.datetime(2026, 8, 1, tzinfo=UTC)))

    def test_filtra_por_particion_cuando_hay_proveedor(self):
        from unittest.mock import patch
        from marketdata.coverage import last_cached_candle_open
        with patch("marketdata.coverage.Candle") as fake:
            (fake.objects.filter.return_value.order_by.return_value
                 .values_list.return_value.first.return_value) = dt.datetime(2026, 7, 31, tzinfo=UTC)
            last_cached_candle_open("bitunix", "BTCUSDT", "1d", dt.datetime(2026, 8, 1, tzinfo=UTC))
            filtros = fake.objects.filter.call_args.kwargs
        # Con proveedor se filtra por partición (poda) y NUNCA por `symbol`
        # suelto, que escanearía todas las particiones y podría mezclar la
        # misma vela de dos proveedores.
        self.assertEqual(filtros["provider_symbol"], "bitunix_btcusdt")
        self.assertNotIn("symbol", filtros)

    def test_sin_proveedor_cae_al_symbol(self):
        from unittest.mock import patch
        from marketdata.coverage import last_cached_candle_open
        with patch("marketdata.coverage.Candle") as fake:
            (fake.objects.filter.return_value.order_by.return_value
                 .values_list.return_value.first.return_value) = None
            last_cached_candle_open(None, "BTCUSDT", "1d", dt.datetime(2026, 8, 1, tzinfo=UTC))
            filtros = fake.objects.filter.call_args.kwargs
        self.assertEqual(filtros["symbol"], "BTCUSDT")
        self.assertNotIn("provider_symbol", filtros)
