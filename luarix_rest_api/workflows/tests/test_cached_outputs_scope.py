"""Dónde se guardan los outputs cacheados entre pasadas, por modo de corrida.

A1 del plan de rendimiento (`docs/plans/backtest_perf_plan.md`): en BACKTEST
esos outputs dejan de vivir en `WorkflowRun.context_data` y pasan a un
diccionario en memoria colgado del propio objeto `WorkflowRun`.

Por qué importaba: `context_data` de un backtest medía 184 KB en la BD real, y
**182 KB (99,2%) eran justamente estos outputs** -- de los cuales 178 KB eran
las 500 velas de cada nodo `get-candles` serializadas, o sea las mismas filas
que se acababan de leer de esa misma base de datos. Y se reescribía entero en
cada vela, ~1.300 veces por corrida.

Lo que estos tests protegen NO es la velocidad (eso se mide, no se testea),
sino las dos invariantes que la hacen segura:

1. **Fuera de backtest no cambia absolutamente nada** -- el usuario pidió
   explícitamente que esto no tocara live/draft/Execute.
2. **Dentro de backtest, lo que un nodo VE es idéntico** -- solo cambia dónde
   está guardado. Hay comportamiento que depende de ello: `MergeExecutor`
   compara `produced_at` contra `pass_time`, y un `{{ $node["x"].json.y }}`
   cuyo nodo no corrió en esta pasada resuelve contra el valor cacheado.
"""

from unittest import TestCase

from workflows.execution.engine import (
    _CACHED_OUTPUTS_KEY,
    _CACHED_PRODUCED_AT_KEY,
    _cached_outputs_for_read,
    _cached_outputs_for_write,
)
from workflows.models import WorkflowRunMode


class _FakeRun:
    """Lo mínimo que miran los helpers: el modo y `context_data`."""

    def __init__(self, run_mode, context_data=None):
        self.run_mode = run_mode
        self.context_data = context_data if context_data is not None else {}


_NO_BACKTEST = (WorkflowRunMode.MANUAL, WorkflowRunMode.ON_CANDLE)


class ModosNoBacktestTests(TestCase):
    """Live, draft y Execute siguen exactamente igual que antes."""

    def test_escribir_deja_los_outputs_en_context_data(self):
        for modo in _NO_BACKTEST:
            with self.subTest(modo=modo):
                run = _FakeRun(modo)
                cached, produced = _cached_outputs_for_write(run)
                cached["nodeA"] = {"value": 1}
                produced["nodeA"] = "2026-01-01T00:00:00+00:00"

                # Persistible: es lo que `run.save(update_fields=["context_data"])`
                # va a mandar a la BD, igual que siempre.
                self.assertEqual(run.context_data[_CACHED_OUTPUTS_KEY], {"nodeA": {"value": 1}})
                self.assertEqual(
                    run.context_data[_CACHED_PRODUCED_AT_KEY],
                    {"nodeA": "2026-01-01T00:00:00+00:00"},
                )

    def test_leer_devuelve_lo_que_haya_en_context_data(self):
        for modo in _NO_BACKTEST:
            with self.subTest(modo=modo):
                run = _FakeRun(modo, {
                    _CACHED_OUTPUTS_KEY: {"nodeA": {"value": 7}},
                    _CACHED_PRODUCED_AT_KEY: {"nodeA": "2026-01-01T00:00:00+00:00"},
                })
                cached, produced = _cached_outputs_for_read(run)
                self.assertEqual(cached, {"nodeA": {"value": 7}})
                self.assertEqual(produced, {"nodeA": "2026-01-01T00:00:00+00:00"})

    def test_leer_no_crea_claves_en_context_data(self):
        # El lector usaba `.get(...)`, no `setdefault`. Se conserva: un
        # `context_data` que no tenía la clave no debe estrenarla solo por
        # leerlo (cambiaría lo que se persiste sin que nadie ejecutara nada).
        run = _FakeRun(WorkflowRunMode.MANUAL)
        _cached_outputs_for_read(run)
        self.assertEqual(run.context_data, {})

    def test_no_se_cuelga_nada_del_objeto_run(self):
        run = _FakeRun(WorkflowRunMode.ON_CANDLE)
        _cached_outputs_for_write(run)
        self.assertIsNone(getattr(run, "_backtest_cached_outputs", None))


class ModoBacktestTests(TestCase):

    def test_context_data_queda_intacto(self):
        # LA razón de ser de A1: el jsonb que se persiste en cada vela ya no
        # lleva los outputs.
        run = _FakeRun(WorkflowRunMode.BACKTEST, {"_internal": {"contador": 1}})
        cached, produced = _cached_outputs_for_write(run)
        cached["node_50"] = {"candles": [{"close": 1.0}] * 500}
        produced["node_50"] = "2026-01-01T00:00:00+00:00"

        self.assertEqual(run.context_data, {"_internal": {"contador": 1}})
        self.assertNotIn(_CACHED_OUTPUTS_KEY, run.context_data)
        self.assertNotIn(_CACHED_PRODUCED_AT_KEY, run.context_data)

    def test_lo_escrito_en_una_pasada_se_lee_en_la_siguiente(self):
        # El motor siembra `state.node_outputs` con esto al empezar cada
        # pasada. Si no sobreviviera entre velas, `MergeExecutor` y las
        # expresiones `$node[...]` verían menos de lo que ven hoy.
        run = _FakeRun(WorkflowRunMode.BACKTEST)
        cached, produced = _cached_outputs_for_write(run)
        cached["bull_ob"] = {"mid": 95000.0}
        produced["bull_ob"] = "2026-01-01T00:00:00+00:00"

        cached_2, produced_2 = _cached_outputs_for_read(run)
        self.assertEqual(cached_2, {"bull_ob": {"mid": 95000.0}})
        self.assertEqual(produced_2, {"bull_ob": "2026-01-01T00:00:00+00:00"})

    def test_lectura_y_escritura_son_el_mismo_diccionario(self):
        run = _FakeRun(WorkflowRunMode.BACKTEST)
        self.assertIs(_cached_outputs_for_read(run)[0], _cached_outputs_for_write(run)[0])
        self.assertIs(_cached_outputs_for_read(run)[1], _cached_outputs_for_write(run)[1])

    def test_leer_antes_de_escribir_no_explota(self):
        # La primera pasada de una corrida lee antes de que exista nada.
        run = _FakeRun(WorkflowRunMode.BACKTEST)
        cached, produced = _cached_outputs_for_read(run)
        self.assertEqual(cached, {})
        self.assertEqual(produced, {})

    def test_dos_runs_no_comparten_cache(self):
        # El diccionario cuelga de la instancia, no de la clase.
        run_a, run_b = _FakeRun(WorkflowRunMode.BACKTEST), _FakeRun(WorkflowRunMode.BACKTEST)
        _cached_outputs_for_write(run_a)[0]["nodeA"] = {"value": "a"}
        self.assertEqual(_cached_outputs_for_read(run_b)[0], {})
