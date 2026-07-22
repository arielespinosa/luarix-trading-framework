"""Lightweight stand-ins for `WorkflowNode`/`WorkflowEdge`/`WorkflowRun` used
by the plain-unittest executor/resolver tests in this package — these tests
exercise pure logic (`node.config`, `node.incoming_edges`,
`state.node_outputs`, `state.run.context_data`) and deliberately avoid
`django.test.TestCase`/a real test database, since none of the code under
test touches the ORM beyond the `incoming_edges.select_related(...).all()`
call chain, which is trivial to fake."""

from workflows.execution.types import ExecutionState


class FakeNodeType:
    def __init__(self, node_kind: str = "standard"):
        self.node_kind = node_kind


class FakeSourceNode:
    def __init__(self, client_id: str, type_id: str = "", node_kind: str = "standard", config=None):
        self.client_id = client_id
        self.type_id = type_id
        self.type = FakeNodeType(node_kind)
        self.config = config or {}


class FakeEdge:
    def __init__(
        self, source_node_id, client_id: str, target_port: str = "in",
        source_port: str = "out", type_id: str = "", node_kind: str = "standard",
        config=None,
    ):
        self.source_node_id = source_node_id
        self.source_port = source_port
        self.target_port = target_port
        self.source_node = FakeSourceNode(client_id, type_id=type_id, node_kind=node_kind, config=config)


class FakeEdgeQuerySet:
    def __init__(self, edges):
        self._edges = edges

    def select_related(self, *args, **kwargs):
        return self

    def all(self):
        return self._edges

    def filter(self, **kwargs):
        matches = [e for e in self._edges if all(getattr(e, k, None) == v for k, v in kwargs.items())]
        return FakeEdgeQuerySet(matches)

    def first(self):
        return self._edges[0] if self._edges else None


class FakeNode:
    def __init__(self, config=None, incoming_edges=None):
        self.config = config or {}
        self.incoming_edges = FakeEdgeQuerySet(incoming_edges or [])


class FakeRun:
    def __init__(self, context_data=None):
        self.context_data = context_data if context_data is not None else {}


def make_state(node_outputs=None, context_data=None) -> ExecutionState:
    return ExecutionState(
        tick=None,
        df=None,
        run=FakeRun(context_data),
        node_outputs=node_outputs or {},
    )
