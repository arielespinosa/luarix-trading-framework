from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

from workflows.execution.compile import CandleNeed, compile_strategy
from workflows.models import WorkflowRunMode

# `compile_strategy(start: datetime, end: datetime, ...)` exige objetos
# `datetime` reales -- strings ISO (lo que había acá antes) solo pasaban
# desapercibidos en los tests que mockean toda la fase de cobertura; los que
# de verdad llegan a `last_cached_candle_open`/`aware()` (coverage.py) revientan
# con `'str' object has no attribute 'utcoffset'`.
_START = datetime.fromisoformat("2024-01-01T00:00:00+00:00")
_END = datetime.fromisoformat("2024-01-02T00:00:00+00:00")


def _patched(**overrides):
    patches = {
        "validate_for_deploy": patch("workflows.execution.compile.validate_for_deploy", return_value=[]),
        "required_param_problems": patch("workflows.execution.compile.required_param_problems", return_value=[]),
        "node_executor_validation_errors": patch(
            "workflows.execution.compile.node_executor_validation_errors", return_value=[]
        ),
        "unresolvable_get_candles_timeframe_errors": patch(
            "workflows.execution.compile.unresolvable_get_candles_timeframe_errors", return_value=[]
        ),
        "enumerate_needs": patch("workflows.execution.compile.enumerate_candle_needs", return_value=[]),
        "has_complete_coverage": patch("workflows.execution.compile.has_complete_coverage", return_value=True),
        "ensure_full_coverage": patch("workflows.execution.compile.ensure_full_coverage"),
    }
    patches.update(overrides)
    return patches


class CompileStrategyPhaseSequencingTests(TestCase):
    """Fase 1 (estructura + params requeridos + `NodeExecutor.validate()`)
    debe frenar ANTES de tocar velas -- estos tests verifican eso a nivel de
    orquestación (`enumerate_candle_needs` y las funciones de validación
    van mockeadas; cada una tiene sus propios tests -- `test_coverage.py`
    para `has_complete_coverage`/`ensure_full_coverage`, este archivo solo
    para la secuencia de `compile_strategy` en sí)."""

    def test_structure_errors_stop_before_node_and_candle_checks(self):
        graph = MagicMock()
        patches = _patched(
            validate_for_deploy=patch(
                "workflows.execution.compile.validate_for_deploy",
                return_value=["El grafo no tiene ningún nodo trigger."],
            )
        )
        with patches["validate_for_deploy"], \
             patches["required_param_problems"] as mock_params, \
             patches["node_executor_validation_errors"] as mock_node_errors, \
             patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"] as mock_has_coverage, \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertFalse(result.ok)
        self.assertEqual(result.errors, ["El grafo no tiene ningún nodo trigger."])
        mock_params.assert_not_called()
        mock_node_errors.assert_not_called()
        mock_has_coverage.assert_not_called()
        mock_ensure_coverage.assert_not_called()

    def test_node_validation_errors_stop_before_candle_checks(self):
        graph = MagicMock()
        patches = _patched(
            required_param_problems=patch(
                "workflows.execution.compile.required_param_problems",
                return_value=["'RSI' necesita un valor para 'Period'."],
            )
        )
        with patches["validate_for_deploy"], \
             patches["required_param_problems"], \
             patches["node_executor_validation_errors"], \
             patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"] as mock_enumerate, \
             patches["has_complete_coverage"] as mock_has_coverage, \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertFalse(result.ok)
        self.assertEqual(result.errors, ["'RSI' necesita un valor para 'Period'."])
        # `enumerate_candle_needs` SÍ se llama (arma la lista completa de
        # steps para el mensaje "plan" inicial) pero el chequeo real de
        # cobertura no debe dispararse si la Fase 1 ya falló.
        mock_enumerate.assert_called_once()
        mock_has_coverage.assert_not_called()
        mock_ensure_coverage.assert_not_called()

    def test_valid_graph_with_complete_coverage_never_calls_the_broker(self):
        graph = MagicMock()
        need = CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="1h", broker_account=MagicMock())
        patches = _patched(enumerate_needs=patch("workflows.execution.compile.enumerate_candle_needs", return_value=[need]))
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"] as mock_has_coverage, \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertTrue(result.ok)
        mock_has_coverage.assert_called_once_with("binance", "BTCUSDT", "1h", _START, _END)
        mock_ensure_coverage.assert_not_called()

    def test_missing_coverage_with_real_broker_fetches_then_succeeds(self):
        graph = MagicMock()
        account = MagicMock(broker_id="BINANCE")
        need = CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="1h", broker_account=account)
        patches = _patched(
            enumerate_needs=patch("workflows.execution.compile.enumerate_candle_needs", return_value=[need]),
            has_complete_coverage=patch(
                "workflows.execution.compile.has_complete_coverage", side_effect=[False, True]
            ),
        )
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"] as mock_has_coverage, \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertTrue(result.ok)
        self.assertEqual(mock_has_coverage.call_count, 2)
        mock_ensure_coverage.assert_called_once_with(account, "BTCUSDT", "1h", _START, _END)

    def test_missing_coverage_without_real_broker_reports_error_and_never_fetches(self):
        graph = MagicMock()
        need = CandleNeed(provider=None, symbol="BTCUSDT", timeframe="1h", broker_account=None)
        patches = _patched(
            enumerate_needs=patch("workflows.execution.compile.enumerate_candle_needs", return_value=[need]),
            has_complete_coverage=patch("workflows.execution.compile.has_complete_coverage", return_value=False),
        )
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"], \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertFalse(result.ok)
        self.assertEqual(len(result.errors), 1)
        self.assertIn("no hay un broker real conectado", result.errors[0])
        mock_ensure_coverage.assert_not_called()

    def test_paper_broker_account_is_treated_like_no_real_broker(self):
        graph = MagicMock()
        paper_account = MagicMock(broker_id="PAPER")
        need = CandleNeed(provider=None, symbol="BTCUSDT", timeframe="1h", broker_account=paper_account)
        patches = _patched(
            enumerate_needs=patch("workflows.execution.compile.enumerate_candle_needs", return_value=[need]),
            has_complete_coverage=patch("workflows.execution.compile.has_complete_coverage", return_value=False),
        )
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"], \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertFalse(result.ok)
        mock_ensure_coverage.assert_not_called()

    def test_broker_still_incomplete_after_fetch_reports_error(self):
        graph = MagicMock()
        account = MagicMock(broker_id="BINANCE")
        need = CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="1h", broker_account=account)
        patches = _patched(
            enumerate_needs=patch("workflows.execution.compile.enumerate_candle_needs", return_value=[need]),
            has_complete_coverage=patch("workflows.execution.compile.has_complete_coverage", return_value=False),
        )
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"], \
             patches["ensure_full_coverage"] as mock_ensure_coverage:
            result = compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END)

        self.assertFalse(result.ok)
        # El mensaje cambió: ahora dice cuántas velas hay de cuántas y qué
        # rango cubren, porque el texto genérico anterior no permitía
        # distinguir "el broker no tiene ese histórico" de "el broker devuelve
        # solo la ventana reciente" (el caso real de Bitunix) ni de "falta un
        # hueco de tres velas". Con `start`/`end` como strings -- solo pasa en
        # este test, los llamadores reales pasan datetimes -- el detalle no se
        # puede calcular y cae al texto sin números, que es justo el
        # comportamiento defensivo que se quiere.
        self.assertIn("Faltan velas de BTCUSDT 1h", result.errors[0])
        mock_ensure_coverage.assert_called_once()


class CompileStrategyModeAndProgressTests(TestCase):
    def test_backtest_mode_passes_get_candles_broker_account_through(self):
        graph = MagicMock()
        data_account = MagicMock()
        patches = _patched()
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], \
             patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"] as mock_enumerate, \
             patches["has_complete_coverage"], patches["ensure_full_coverage"]:
            compile_strategy(
                graph, WorkflowRunMode.BACKTEST, start=_START, end=_END,
                get_candles_broker_account=data_account,
            )

        mock_enumerate.assert_called_once_with(graph, WorkflowRunMode.BACKTEST, data_account, symbol=None)

    def test_manual_and_on_candle_modes_pass_none_when_not_given(self):
        graph = MagicMock()
        patches = _patched()
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], \
             patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"] as mock_enumerate, \
             patches["has_complete_coverage"], patches["ensure_full_coverage"]:
            compile_strategy(graph, WorkflowRunMode.ON_CANDLE, start=_START, end=_END)

        mock_enumerate.assert_called_once_with(graph, WorkflowRunMode.ON_CANDLE, None, symbol=None)

    def test_progress_callback_sends_plan_then_running_then_ok_for_each_step(self):
        graph = MagicMock()
        need = CandleNeed(provider="binance", symbol="BTCUSDT", timeframe="1h", broker_account=MagicMock())
        patches = _patched(enumerate_needs=patch("workflows.execution.compile.enumerate_candle_needs", return_value=[need]))
        on_progress = MagicMock()
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"], patches["ensure_full_coverage"]:
            compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END, on_progress=on_progress)

        calls = on_progress.call_args_list
        # Primer mensaje: el plan completo (2 pasos fijos + 1 de velas).
        self.assertEqual(calls[0].args[0], "__plan__")
        self.assertEqual(calls[0].args[1], "plan")
        plan_steps = calls[0].args[2]
        self.assertEqual([s["key"] for s in plan_steps], ["validate_structure", "validate_nodes", "candles:binance:BTCUSDT:1h"])
        # Luego running/ok para cada paso, en orden (siempre con el 3er
        # posicional -- `_report` pasa `message=None` explícito).
        self.assertIn(call("validate_structure", "running", None), calls)
        self.assertIn(call("validate_structure", "ok", None), calls)
        self.assertIn(call("validate_nodes", "running", None), calls)
        self.assertIn(call("validate_nodes", "ok", None), calls)
        self.assertIn(call("candles:binance:BTCUSDT:1h", "running", None), calls)
        self.assertIn(call("candles:binance:BTCUSDT:1h", "ok", None), calls)

    def test_progress_callback_reports_error_status_and_stops(self):
        graph = MagicMock()
        patches = _patched(
            validate_for_deploy=patch(
                "workflows.execution.compile.validate_for_deploy", return_value=["El grafo tiene un ciclo."]
            )
        )
        on_progress = MagicMock()
        with patches["validate_for_deploy"], patches["required_param_problems"], \
             patches["node_executor_validation_errors"], patches["unresolvable_get_candles_timeframe_errors"], \
             patches["enumerate_needs"], \
             patches["has_complete_coverage"], patches["ensure_full_coverage"]:
            compile_strategy(graph, WorkflowRunMode.MANUAL, start=_START, end=_END, on_progress=on_progress)

        calls = on_progress.call_args_list
        self.assertIn(call("validate_structure", "running", None), calls)
        self.assertIn(call("validate_structure", "error", "El grafo tiene un ciclo."), calls)
        # Nunca llega a "validate_nodes".
        self.assertNotIn("validate_nodes", [c.args[0] for c in calls])


# --- Fuente de datos del backtest -------------------------------------------

class _CuentaFalsa:
    def __init__(self, broker_id):
        self.broker_id = broker_id


class DataAccountForBacktestTests(TestCase):
    """`_data_account_for_backtest`: de dónde se COMPLETAN las velas.

    Con qué EJECUTA una estrategia (su sub-nodo Broker, casi siempre
    `paperbroker` en backtest) y de dónde salen sus DATOS son dos cosas
    distintas. Antes se resolvían con la misma respuesta, así que un grafo con
    paperbroker no podía descargar nada y el backtest moría con "no hay un
    broker real conectado que pueda completarlas" aunque el usuario hubiera
    elegido una fuente al lanzarlo."""

    def test_en_backtest_la_fuente_elegida_cubre_a_paperbroker(self):
        from workflows.execution.compile import _data_account_for_backtest
        fuente = _CuentaFalsa("BITUNIX")
        resuelta = _data_account_for_backtest(
            WorkflowRunMode.BACKTEST, _CuentaFalsa("PAPER"), fuente)
        self.assertIs(resuelta, fuente)

    def test_en_backtest_tambien_cubre_cuando_el_grafo_no_resuelve_ninguna(self):
        from workflows.execution.compile import _data_account_for_backtest
        fuente = _CuentaFalsa("BITUNIX")
        self.assertIs(
            _data_account_for_backtest(WorkflowRunMode.BACKTEST, None, fuente), fuente)

    def test_un_broker_real_cableado_en_el_grafo_gana_al_selector(self):
        # Si alguien cableó Bitunix a su On Candle, sus velas salen de ahí --
        # el selector solo cubre el hueco, no lo pisa.
        from workflows.execution.compile import _data_account_for_backtest
        del_grafo = _CuentaFalsa("BINANCE")
        resuelta = _data_account_for_backtest(
            WorkflowRunMode.BACKTEST, del_grafo, _CuentaFalsa("BITUNIX"))
        self.assertIs(resuelta, del_grafo)

    def test_una_fuente_PAPER_no_cubre_nada(self):
        from workflows.execution.compile import _data_account_for_backtest
        propia = _CuentaFalsa("PAPER")
        self.assertIs(
            _data_account_for_backtest(WorkflowRunMode.BACKTEST, propia, _CuentaFalsa("PAPER")),
            propia,
        )

    def test_fuera_de_backtest_no_se_toca_nada(self):
        # En vivo la cuenta del grafo es la única fuente legítima.
        from workflows.execution.compile import _data_account_for_backtest
        del_grafo = _CuentaFalsa("PAPER")
        for modo in (WorkflowRunMode.MANUAL, WorkflowRunMode.ON_CANDLE):
            with self.subTest(modo=modo):
                self.assertIs(
                    _data_account_for_backtest(modo, del_grafo, _CuentaFalsa("BITUNIX")),
                    del_grafo,
                )
