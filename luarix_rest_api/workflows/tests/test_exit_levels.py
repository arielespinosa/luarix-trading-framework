"""El TP/SL se ancla al precio REAL de entrada, no al cierre de la vela que
colocó la orden.

El caso que motiva todo esto (reportado con logs reales): con el precio en
63.872 se deja un `limit-order` en 60.000 y un stop-loss del 1%. El código
viejo escribía 63.233 -- el 1% por debajo del CIERRE -- y cuando la entrada
llenaba a 60.000, el stop-loss de un LARGO quedaba 3.233 dólares POR ENCIMA
del precio de compra. En el simulador saltaba en la misma vela; en un
exchange real es una orden sin sentido.
"""

from unittest import TestCase

from workflows.execution.exit_levels import (
    normalize_kind,
    resolve_exit_level,
    resolve_exit_pair,
)
from workflows.execution.nodes.execution import _build_exit_plan
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeGraph, FakeNode, FakeRun, FakeStrategy


class _Tick:
    def __init__(self, close):
        self.close = close


def _state(close=63872.01, side="BUY", outputs=None, nodes=None):
    state = ExecutionState(
        tick=_Tick(close), df=None, node_outputs={},
        run=FakeRun(graph=FakeGraph(strategy=FakeStrategy(side=side))),
    )
    for pk, output in (outputs or {}).items():
        state.node_outputs[pk] = NodeExecutionResult(output=output)
    for pk, type_id in (nodes or {}).items():
        state.executed_nodes[pk] = type("N", (), {"type_id": type_id})()
    return state


class PercentAnchoringTests(TestCase):
    """El corazón del arreglo."""

    def test_stop_loss_de_un_largo_queda_debajo_de_la_entrada(self):
        plan = {"kind": "percent", "value": 1.0}
        level = resolve_exit_level(plan, direction=-1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 59400.0)
        # Y no el 63.233 de antes (1% bajo el cierre de 63.872), que estaba
        # por ENCIMA de la entrada.
        self.assertLess(level, 60000.0)

    def test_take_profit_de_un_largo_queda_encima_de_la_entrada(self):
        plan = {"kind": "percent", "value": 1.0}
        level = resolve_exit_level(plan, direction=1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 60600.0)

    def test_en_corto_se_invierten_los_dos(self):
        sl = resolve_exit_level({"kind": "percent", "value": 2}, direction=-1, is_buy=False, fill_price=100.0)
        tp = resolve_exit_level({"kind": "percent", "value": 2}, direction=1, is_buy=False, fill_price=100.0)
        self.assertAlmostEqual(sl, 102.0)  # el stop de un corto va ARRIBA
        self.assertAlmostEqual(tp, 98.0)

    def test_cada_tramo_recibe_su_propio_nivel(self):
        # Lo que hace que el plan importe el doble en `tranche-entry`: los 3
        # tramos llenan a precios distintos, asi que un TP por porcentaje
        # tiene que dar 3 objetivos distintos. Con un numero precalculado los
        # tres compartian el mismo.
        plan = {"kind": "percent", "value": 6}
        niveles = [resolve_exit_level(plan, direction=1, is_buy=True, fill_price=p) for p in (100.0, 95.0, 90.0)]
        self.assertEqual(len(set(niveles)), 3)


class KindTests(TestCase):
    def test_price_es_absoluto_y_no_se_ancla(self):
        level = resolve_exit_level({"kind": "price", "value": 58000}, direction=-1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 58000.0)

    def test_atr_multiple_usa_la_referencia_capturada(self):
        plan = {"kind": "atr", "value": 2, "atr_mult": 1.5, "refs": {"atr": 400.0}}
        level = resolve_exit_level(plan, direction=-1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 60000.0 - 1.5 * 400.0)

    def test_structure_atr_usa_el_order_block_y_el_swing(self):
        plan = {
            "kind": "structure_atr", "value": 2, "atr_mult": 0.5,
            "refs": {"ob_bottom": 59500.0, "swing_low": 59200.0, "atr": 400.0},
        }
        level = resolve_exit_level(plan, direction=-1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 59200.0 - 0.5 * 400.0)  # min(ob, swing) - 0.5*ATR

    def test_structure_atr_sin_estructura_cae_al_porcentaje(self):
        # Nunca `None`: quedarse sin stop-loss es peor que tener uno aproximado.
        plan = {"kind": "structure_atr", "value": 2, "refs": {}}
        level = resolve_exit_level(plan, direction=-1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 58800.0)

    def test_bb50_target_se_recorta_con_la_banda(self):
        plan = {"kind": "bb50_target", "value": 6, "refs": {"bb50_middle": 62000.0}}
        level = resolve_exit_level(plan, direction=1, is_buy=True, fill_price=60000.0)
        # 6% daria 63.600, pero la banda media manda: min(63600, 62000)
        self.assertAlmostEqual(level, 62000.0)

    def test_rr_mide_el_riesgo_real_de_esta_entrada(self):
        # `rr` era una opcion del catalogo que el codigo NUNCA implemento: se
        # elegia y hacia lo mismo que "percent" sin avisar. Solo se puede
        # calcular con el precio de entrada, que es justo lo que faltaba.
        level = resolve_exit_level(
            {"kind": "rr", "value": 2}, direction=1, is_buy=True, fill_price=60000.0, stop_loss_level=59400.0
        )
        self.assertAlmostEqual(level, 60000.0 + 2 * 600.0)

    def test_rr_sin_stop_loss_cae_al_porcentaje(self):
        level = resolve_exit_level({"kind": "rr", "value": 4}, direction=1, is_buy=True, fill_price=100.0)
        self.assertAlmostEqual(level, 104.0)


class NormalizationTests(TestCase):
    def test_el_guion_del_catalogo_y_el_guion_bajo_del_codigo_son_lo_mismo(self):
        # Bug silencioso real: el panel guardaba "structure-atr" y el codigo
        # comparaba contra "structure_atr", asi que elegir "Structure + ATR
        # buffer" caia al porcentaje sin decir nada.
        self.assertEqual(normalize_kind("structure-atr"), "structure_atr")
        self.assertEqual(normalize_kind("  STRUCTURE_ATR "), "structure_atr")
        self.assertEqual(normalize_kind(None), "percent")

        refs = {"ob_bottom": 59500.0, "swing_low": 59200.0, "atr": 400.0}
        con_guion = resolve_exit_level(
            {"kind": "structure-atr", "value": 2, "atr_mult": 0.5, "refs": refs},
            direction=-1, is_buy=True, fill_price=60000.0,
        )
        self.assertAlmostEqual(con_guion, 59000.0)


class LegacyFormatTests(TestCase):
    def test_un_float_pelado_se_devuelve_tal_cual(self):
        # Un WorkflowRun vivo con una entrada colocada ANTES de este cambio y
        # llenada despues: su context_data tiene el numero viejo. No hay que
        # migrar datos para que siga funcionando.
        self.assertAlmostEqual(resolve_exit_level(95.0, direction=-1, is_buy=True, fill_price=60000.0), 95.0)

    def test_none_sigue_significando_nada_que_colocar(self):
        self.assertIsNone(resolve_exit_level(None, direction=-1, is_buy=True, fill_price=1.0))


class ResolveExitPairTests(TestCase):
    def test_el_stop_loss_se_resuelve_primero_para_que_rr_lo_vea(self):
        sl, tp = resolve_exit_pair(
            {"kind": "percent", "value": 1}, {"kind": "rr", "value": 3}, is_buy=True, fill_price=60000.0,
        )
        self.assertAlmostEqual(sl, 59400.0)
        self.assertAlmostEqual(tp, 60000.0 + 3 * 600.0)


class BuildExitPlanTests(TestCase):
    """Lo que el NODO guarda durante la pasada."""

    def _nodo_con_estructura(self):
        edges = [
            FakeEdge(source_node_id=1, client_id="ob", type_id="bullish-ob"),
            FakeEdge(source_node_id=2, client_id="swing", type_id="swing-low"),
            FakeEdge(source_node_id=3, client_id="atr", type_id="atr"),
            FakeEdge(source_node_id=4, client_id="bb", type_id="bollinger-bands"),
        ]
        state = _state(
            outputs={
                1: [{"top": 60500.0, "bottom": 59500.0}],
                2: [{"low": 59200.0}],
                3: {"atr": 400.0},
                4: {"middle": 62000.0},
            },
            nodes={1: "bullish-ob", 2: "swing-low", 3: "atr", 4: "bollinger-bands"},
        )
        return FakeNode({"type": "structure-atr", "value": 2}, incoming_edges=edges), state

    def test_captura_las_referencias_de_estructura(self):
        node, state = self._nodo_con_estructura()
        plan = _build_exit_plan(node, state, direction=-1)
        self.assertEqual(plan["kind"], "structure_atr")
        self.assertEqual(plan["refs"]["ob_bottom"], 59500.0)
        self.assertEqual(plan["refs"]["swing_low"], 59200.0)
        self.assertEqual(plan["refs"]["atr"], 400.0)
        self.assertEqual(plan["refs"]["bb50_middle"], 62000.0)

    def test_el_plan_capturado_da_el_nivel_correcto_al_llenar(self):
        node, state = self._nodo_con_estructura()
        plan = _build_exit_plan(node, state, direction=-1)
        level = resolve_exit_level(plan, direction=-1, is_buy=True, fill_price=60000.0)
        self.assertAlmostEqual(level, 59200.0 - 0.5 * 400.0)

    def test_sin_estructura_conectada_el_plan_no_trae_refs(self):
        node = FakeNode({"type": "percent", "value": 1})
        plan = _build_exit_plan(node, _state(), direction=-1)
        self.assertEqual(plan["refs"], {})
        self.assertEqual(plan["kind"], "percent")

    def test_el_preview_usa_el_cierre_y_no_se_usa_para_colocar(self):
        # `preview` es lo unico que sigue mirando `tick.close` -- solo para
        # que el log/panel enseñen un numero mientras la entrada no ha
        # llenado. El nivel de verdad sale del fill.
        node = FakeNode({"type": "percent", "value": 1})
        plan = _build_exit_plan(node, _state(close=63872.01), direction=-1)
        self.assertAlmostEqual(plan["preview"], 63872.01 * 0.99)
        self.assertNotAlmostEqual(
            plan["preview"], resolve_exit_level(plan, direction=-1, is_buy=True, fill_price=60000.0)
        )

    def test_los_defaults_por_direccion_son_los_del_catalogo(self):
        sl = _build_exit_plan(FakeNode(), _state(), direction=-1)
        tp = _build_exit_plan(FakeNode(), _state(), direction=1)
        self.assertEqual(sl["value"], 2)  # default de stop-loss
        self.assertEqual(tp["value"], 4)  # default de take-profit
