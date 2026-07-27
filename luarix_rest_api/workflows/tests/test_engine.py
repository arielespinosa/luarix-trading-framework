"""Regresión de `WorkflowEngine._should_skip_node` tras generalizar el
branch-pruning true/false: antes hardcodeado a `type_id in ("if", "if-else")`,
ahora data-driven sobre `source_node.type.outputs` (cualquier nodo que
declare AMBOS puertos "true"/"false"). Confirma que "if" sigue igual Y que un
nodo nuevo (p. ej. "max-filled-operations") obtiene el mismo pruning real sin
tocar este archivo de nuevo."""

from unittest import TestCase

from workflows.execution.engine import WorkflowEngine
from workflows.execution.types import ExecutionState, NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, FakeRun

IF_OUTPUTS = [{"id": "true", "label": "True"}, {"id": "false", "label": "False"}]
PASSTHROUGH_OUTPUTS = [{"id": "out", "label": "Output"}]


class _FakeNodeType:
    def __init__(self, outputs):
        self.outputs = outputs


class _FakeExecutedNode:
    def __init__(self, outputs):
        self.type = _FakeNodeType(outputs)


def _state(executed_nodes=None, node_outputs=None) -> ExecutionState:
    state = ExecutionState(tick=None, df=None, run=FakeRun(), node_outputs=node_outputs or {})
    state.executed_nodes = executed_nodes or {}
    return state


class ShouldSkipNodeTests(TestCase):
    def test_trigger_node_without_incoming_edges_never_skipped(self):
        node = FakeNode(incoming_edges=[])
        self.assertFalse(WorkflowEngine._should_skip_node(node, _state(), db_edges=None))

    def test_if_true_result_opens_true_port_and_prunes_false_port(self):
        node_true = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="if1", source_port="true")])
        node_false = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="if1", source_port="false")])
        state = _state(
            executed_nodes={1: _FakeExecutedNode(IF_OUTPUTS)},
            node_outputs={1: NodeExecutionResult(output={"result": True})},
        )
        self.assertFalse(WorkflowEngine._should_skip_node(node_true, state, db_edges=None))
        self.assertTrue(WorkflowEngine._should_skip_node(node_false, state, db_edges=None))

    def test_if_false_result_opens_false_port_and_prunes_true_port(self):
        node_true = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="if1", source_port="true")])
        node_false = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="if1", source_port="false")])
        state = _state(
            executed_nodes={1: _FakeExecutedNode(IF_OUTPUTS)},
            node_outputs={1: NodeExecutionResult(output={"result": False})},
        )
        self.assertTrue(WorkflowEngine._should_skip_node(node_true, state, db_edges=None))
        self.assertFalse(WorkflowEngine._should_skip_node(node_false, state, db_edges=None))

    def test_new_gate_node_type_prunes_same_as_if(self):
        # No es "if"/"if-else" -- prueba que la generalización basada en
        # puertos (no en type_id) alcanza a cualquier nodo de dos puertos.
        node_true = FakeNode(incoming_edges=[FakeEdge(source_node_id=2, client_id="gate1", source_port="true")])
        node_false = FakeNode(incoming_edges=[FakeEdge(source_node_id=2, client_id="gate1", source_port="false")])
        state = _state(
            executed_nodes={2: _FakeExecutedNode(IF_OUTPUTS)},
            node_outputs={2: NodeExecutionResult(output={"result": True, "count": 0, "threshold": 1})},
        )
        self.assertFalse(WorkflowEngine._should_skip_node(node_true, state, db_edges=None))
        self.assertTrue(WorkflowEngine._should_skip_node(node_false, state, db_edges=None))

    def test_non_gate_upstream_path_always_open(self):
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=3, client_id="passthrough", source_port="out")])
        state = _state(executed_nodes={3: _FakeExecutedNode(PASSTHROUGH_OUTPUTS)})
        self.assertFalse(WorkflowEngine._should_skip_node(node, state, db_edges=None))

    def test_single_edge_from_unexecuted_gate_is_conservatively_skipped(self):
        # source_node_id 99 nunca se agregó a executed_nodes (saltado/
        # deshabilitado en esta pasada) -- sin otra arista con path abierto,
        # el default conservador es saltar también (comportamiento
        # preexistente, no modificado por esta generalización).
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=99, client_id="gone", source_port="true")])
        self.assertTrue(WorkflowEngine._should_skip_node(node, _state(), db_edges=None))

    def test_second_open_edge_rescues_node_even_if_first_edge_unresolved(self):
        node = FakeNode(incoming_edges=[
            FakeEdge(source_node_id=99, client_id="gone", source_port="true"),
            FakeEdge(source_node_id=3, client_id="passthrough", source_port="out"),
        ])
        state = _state(executed_nodes={3: _FakeExecutedNode(PASSTHROUGH_OUTPUTS)})
        self.assertFalse(WorkflowEngine._should_skip_node(node, state, db_edges=None))

    def test_non_gate_source_that_has_not_run_yet_never_blocks(self):
        """Regresión real (`test_execute_modes.py::
        test_cascade_from_intermediate_node_runs_only_it_and_descendants` la
        atrapó primero): un origen que NUNCA es un gate booleano (tipo
        estático, no depende de si corrió) no debe bloquear aunque todavía
        no haya corrido en esta pasada -- ej. una rama de otro trigger, o un
        hermano deshabilitado. Antes esto se confundía con "gate que aún no
        corrió, conservador: podría bloquear" porque ambas preguntas se
        resolvían con `state.executed_nodes`; ahora `nodes_by_pk` responde
        "¿es un gate?" de forma estática, sin importar `executed_nodes`."""
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=7, client_id="sibling", source_port="out")])
        sibling = _FakeExecutedNode(PASSTHROUGH_OUTPUTS)
        state = _state()  # sibling NUNCA ejecutó en esta pasada -- executed_nodes vacío
        self.assertFalse(
            WorkflowEngine._should_skip_node(node, state, db_edges=None, nodes_by_pk={7: sibling})
        )

    def test_unexecuted_gate_still_conservatively_blocks_even_with_nodes_by_pk(self):
        """Contraparte del test anterior: si el origen SÍ es un gate booleano
        (estáticamente) pero todavía no corrió, sigue siendo conservador --
        `nodes_by_pk` solo cambia la respuesta para orígenes que NUNCA
        podrían bloquear, no relaja el chequeo real de gates."""
        node = FakeNode(incoming_edges=[FakeEdge(source_node_id=1, client_id="if1", source_port="true")])
        gate = _FakeExecutedNode(IF_OUTPUTS)
        state = _state()  # el gate todavía no corrió -- sin node_outputs[1]
        self.assertTrue(
            WorkflowEngine._should_skip_node(node, state, db_edges=None, nodes_by_pk={1: gate})
        )
