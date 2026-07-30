"""Un cable a un puerto de DATOS no es una compuerta.

Bug reportado con logs reales, y del peor tipo -- silencioso y capaz de
invalidar un backtest entero. Grafo del usuario (estrategia "test-oss"):

    node_9(if).true       -> node_11(limit-order).in          <- la compuerta
    node_1(on-candle).out -> node_11(limit-order).structure    <- DATOS

Tres velas seguidas con `if: {"result": false}` y, debajo de cada una, "Orden
limit order colocada". La causa: `gate_triggered` ignoraba `edge.target_port`
y hacía un OR sobre TODAS las aristas entrantes. La del IF daba False, pero la
vela que llega por `structure` es un dict no vacío -- truthy -- y el OR la
tomaba por señal de disparo.
"""

from unittest import TestCase

from workflows.execution.nodes._shared import (
    _upstream_triggered,
    gate_port_ids,
    gate_triggered,
)
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state

# Puertos de `limit-order` tal como los declara el catálogo.
LIMIT_ORDER_INPUTS = [
    {"id": "in", "label": "Input", "data_type": "any"},
    {"id": "structure", "label": "Structure (Order Block)", "data_type": "structure"},
    {"id": "chart", "label": "Chart", "data_type": "chart", "is_subnode_slot": True},
]

# Puertos de `stop-loss`/`take-profit`.
STOP_LOSS_INPUTS = [
    {"id": "gate", "label": "Gate", "data_type": "any"},
    {"id": "structure", "label": "Structure (OB/Swing)", "data_type": "structure"},
    {"id": "reference", "label": "Reference (ATR/BB)", "data_type": "series"},
    {"id": "chart", "label": "Chart", "data_type": "chart", "is_subnode_slot": True},
]


class _FakeIf:
    """Un nodo con dos puertos de salida, que es lo que `gate_edge_is_open`
    usa para reconocer una compuerta booleana."""

    type_id = "if"

    def __init__(self):
        self.type = type("T", (), {"outputs": [{"id": "true"}, {"id": "false"}]})()


class _FakeOnCandle:
    type_id = "on-candle"

    def __init__(self):
        self.type = type("T", (), {"outputs": [{"id": "out"}]})()


def _estado_del_bug():
    """El grafo exacto del reporte: un IF en False por `in`, y un on-candle
    con su vela por `structure`."""
    state = make_state()
    state.executed_nodes[9] = _FakeIf()
    state.node_outputs[9] = NodeExecutionResult(output={"result": False, "logic": "and"})
    state.executed_nodes[1] = _FakeOnCandle()
    state.node_outputs[1] = NodeExecutionResult(output={"close": 63984.28, "symbol": "BTCUSDT"})
    edges = [
        FakeEdge(source_node_id=9, client_id="if", target_port="in", source_port="true", type_id="if"),
        FakeEdge(source_node_id=1, client_id="on_candle", target_port="structure",
                 source_port="out", type_id="on-candle"),
    ]
    return state, edges


class ElBugReportadoTests(TestCase):
    def test_un_if_en_false_ya_no_deja_pasar_la_vela_por_structure(self):
        state, edges = _estado_del_bug()
        node = FakeNode(incoming_edges=edges, inputs=LIMIT_ORDER_INPUTS)
        self.assertFalse(gate_triggered(node, state))

    def test_ni_sin_los_puertos_declarados_vuelve_el_bug(self):
        # Los DOS arreglos son independientes, y cualquiera de los dos basta
        # para tapar este caso -- por eso aquí, sin `inputs` (o sea sin filtro
        # por puerto), sigue sin disparar: el AND sobre las compuertas ve el IF
        # cerrado y con eso ya no hay nada que discutir.
        state, edges = _estado_del_bug()
        node = FakeNode(incoming_edges=edges)  # sin `inputs`
        self.assertFalse(gate_triggered(node, state))

    def test_con_el_if_en_true_si_dispara(self):
        state, edges = _estado_del_bug()
        state.node_outputs[9] = NodeExecutionResult(output={"result": True, "logic": "and"})
        node = FakeNode(incoming_edges=edges, inputs=LIMIT_ORDER_INPUTS)
        self.assertTrue(gate_triggered(node, state))


class PuertosDeDatosTests(TestCase):
    def test_solo_datos_conectados_nunca_dispara(self):
        # Un limit-order con SOLO el Order Block cableado y ninguna compuerta:
        # no hay señal, así que no coloca nada.
        state = make_state()
        state.executed_nodes[1] = _FakeOnCandle()
        state.node_outputs[1] = NodeExecutionResult(output=[{"top": 1.0, "bottom": 0.5}])
        node = FakeNode(
            incoming_edges=[FakeEdge(source_node_id=1, client_id="ob", target_port="structure")],
            inputs=LIMIT_ORDER_INPUTS,
        )
        self.assertFalse(gate_triggered(node, state))

    def test_el_puerto_reference_de_un_stop_loss_tampoco_dispara(self):
        state = make_state()
        state.executed_nodes[3] = type("N", (), {"type_id": "atr", "type": type("T", (), {"outputs": [{"id": "out"}]})()})()
        state.node_outputs[3] = NodeExecutionResult(output={"atr": 400.0})
        node = FakeNode(
            incoming_edges=[FakeEdge(source_node_id=3, client_id="atr", target_port="reference")],
            inputs=STOP_LOSS_INPUTS,
        )
        self.assertFalse(gate_triggered(node, state))

    def test_la_compuerta_gate_de_un_stop_loss_si_dispara(self):
        state = make_state()
        state.executed_nodes[11] = type("N", (), {"type_id": "limit-order", "type": type("T", (), {"outputs": [{"id": "out"}]})()})()
        state.node_outputs[11] = NodeExecutionResult(output={"exchange_order_id": "1"})
        node = FakeNode(
            incoming_edges=[FakeEdge(source_node_id=11, client_id="lo", target_port="gate")],
            inputs=STOP_LOSS_INPUTS,
        )
        self.assertTrue(gate_triggered(node, state))


class UpstreamTriggeredTests(TestCase):
    """`market-order` usa el otro helper -- mismo filtro por puerto."""

    def test_market_order_no_dispara_por_un_puerto_de_datos(self):
        state, edges = _estado_del_bug()
        node = FakeNode(incoming_edges=edges, inputs=LIMIT_ORDER_INPUTS)
        self.assertFalse(_upstream_triggered(node, state))


class CompuertasEnANDTests(TestCase):
    """Dos gates en paralelo: hacen falta LOS DOS abiertos.

    Antes era OR, y estaba documentado como una trampa a evitar en vez de
    arreglado ("un gate de riesgo debe ir EN SERIE, no en paralelo"): con OR,
    poner un límite de riesgo en paralelo a la señal no protegía nada, porque
    la señal sola ya disparaba. Con AND, serie y paralelo significan lo mismo.
    """

    def _dos_gates(self, primero: bool, segundo: bool):
        state = make_state()
        for pk, resultado in ((9, primero), (7, segundo)):
            state.executed_nodes[pk] = _FakeIf()
            state.node_outputs[pk] = NodeExecutionResult(output={"result": resultado})
        edges = [
            FakeEdge(source_node_id=9, client_id="if_a", target_port="in", source_port="true", type_id="if"),
            FakeEdge(source_node_id=7, client_id="if_b", target_port="in", source_port="true", type_id="if"),
        ]
        return FakeNode(incoming_edges=edges, inputs=LIMIT_ORDER_INPUTS), state

    def test_los_dos_abiertos_dispara(self):
        node, state = self._dos_gates(True, True)
        self.assertTrue(gate_triggered(node, state))

    def test_uno_cerrado_no_dispara(self):
        node, state = self._dos_gates(True, False)
        self.assertFalse(gate_triggered(node, state))
        node, state = self._dos_gates(False, True)
        self.assertFalse(gate_triggered(node, state))

    def test_un_upstream_que_no_corrio_cuenta_como_cerrado(self):
        # Dirección conservadora a propósito: en un motor que mueve dinero,
        # ante la duda no se opera.
        state = make_state()
        state.executed_nodes[9] = _FakeIf()
        state.node_outputs[9] = NodeExecutionResult(output={"result": True})
        edges = [
            FakeEdge(source_node_id=9, client_id="if_a", target_port="in", source_port="true", type_id="if"),
            FakeEdge(source_node_id=7, client_id="nunca_corrio", target_port="in"),
        ]
        node = FakeNode(incoming_edges=edges, inputs=LIMIT_ORDER_INPUTS)
        self.assertFalse(gate_triggered(node, state))

    def test_sin_ninguna_compuerta_conectada_no_dispara(self):
        node = FakeNode(inputs=LIMIT_ORDER_INPUTS)
        self.assertFalse(gate_triggered(node, make_state()))


class SubNodosTests(TestCase):
    def test_un_broker_enchufado_no_bloquea_el_and(self):
        # Un sub-nodo (Broker/Chart) es configuración: `is_executable=False`,
        # nunca corre y nunca produce output. Con el AND, tratarlo como cable
        # lo convertiría en un "cerrado" permanente y NINGÚN nodo con un broker
        # enchufado dispararía jamás.
        state = make_state()
        state.executed_nodes[9] = _FakeIf()
        state.node_outputs[9] = NodeExecutionResult(output={"result": True})
        edges = [
            FakeEdge(source_node_id=9, client_id="if_a", target_port="in", source_port="true", type_id="if"),
            FakeEdge(source_node_id=2, client_id="broker", target_port="broker",
                     type_id="paperbroker", node_kind="subnode"),
        ]
        node = FakeNode(incoming_edges=edges)  # sin `inputs`: el filtro es por origen
        self.assertTrue(gate_triggered(node, state))


class GatePortIdsTests(TestCase):
    def test_deriva_las_compuertas_del_catalogo(self):
        self.assertEqual(gate_port_ids(FakeNode(inputs=LIMIT_ORDER_INPUTS)), {"in"})
        self.assertEqual(gate_port_ids(FakeNode(inputs=STOP_LOSS_INPUTS)), {"gate"})

    def test_sin_puertos_declarados_devuelve_none(self):
        # `None` significa "no sé", y los helpers caen al criterio antiguo en
        # vez de dejar un nodo sin poder disparar nunca.
        self.assertIsNone(gate_port_ids(FakeNode()))
        self.assertIsNone(gate_port_ids(FakeNode(inputs=[])))

    def test_un_nodo_con_solo_puertos_de_datos_devuelve_none(self):
        # Ningún puerto de compuerta -> `None`, no un set vacío: un set vacío
        # haría que NINGUNA arista contara y el nodo no dispararía jamás.
        solo_datos = [{"id": "structure", "data_type": "structure"}]
        self.assertIsNone(gate_port_ids(FakeNode(inputs=solo_datos)))
