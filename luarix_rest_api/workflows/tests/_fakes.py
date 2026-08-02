"""Lightweight stand-ins for `WorkflowNode`/`WorkflowEdge`/`WorkflowRun` used
by the plain-unittest executor/resolver tests in this package — these tests
exercise pure logic (`node.config`, `node.incoming_edges`,
`state.node_outputs`, `state.run.context_data`) and deliberately avoid
`django.test.TestCase`/a real test database, since none of the code under
test touches the ORM beyond the `incoming_edges.select_related(...).all()`
call chain, which is trivial to fake."""

from workflows.execution.types import ExecutionState


class FakeNodeType:
    def __init__(self, node_kind: str = "standard", inputs=None):
        self.node_kind = node_kind
        self.inputs = inputs


class FakeSourceNode:
    def __init__(self, client_id: str, type_id: str = "", node_kind: str = "standard", config=None, pk=None):
        self.client_id = client_id
        self.type_id = type_id
        self.type = FakeNodeType(node_kind)
        self.config = config or {}
        # `nodes/execution.py::_upstream_order_side` llavea por `source.pk`
        # (dedup + lookup en `state.node_outputs`) -- default `None` en vez de
        # exigirlo siempre para no romper construcciones directas de
        # `FakeSourceNode` que no lo necesitan; `FakeEdge` de abajo sí lo pasa
        # siempre, tomándolo de `source_node_id`.
        self.pk = pk
        # La misma función hace BFS más de un salto hacia atrás (el cableado
        # normal encadena limit-order -> take-profit -> stop-loss) -- sin
        # esto, un `FakeSourceNode` sin más padres (el caso normal, un nodo
        # hoja tipo indicador/estructura) revienta con `AttributeError` en vez
        # de simplemente no tener más aristas que recorrer. Vacío por
        # defecto -- pasar `incoming_edges=[...]` solo si un test necesita un
        # grafo de más de un salto.
        self.incoming_edges = FakeEdgeQuerySet([])


class FakeEdge:
    def __init__(
        self, source_node_id, client_id: str, target_port: str = "in",
        source_port: str = "out", type_id: str = "", node_kind: str = "standard",
        config=None,
    ):
        self.source_node_id = source_node_id
        self.source_port = source_port
        self.target_port = target_port
        self.source_node = FakeSourceNode(
            client_id, type_id=type_id, node_kind=node_kind, config=config, pk=source_node_id,
        )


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
    """`inputs` opcional: la lista de puertos de entrada tal como los declara
    el catálogo (`[{"id": "in", "data_type": "any"}, ...]`). Sin ella,
    `gate_port_ids` devuelve `None` y los helpers de compuerta se quedan con el
    criterio antiguo de mirar TODAS las aristas -- lo que mantiene válidos los
    tests que no se ocupan de puertos. Los que sí, la pasan."""

    def __init__(self, config=None, incoming_edges=None, inputs=None, client_id="fake_node", pk=1):
        self.config = config or {}
        self.incoming_edges = FakeEdgeQuerySet(incoming_edges or [])
        self.type = FakeNodeType(inputs=inputs)
        # Los executors lo usan en sus mensajes de log ("el nodo X no colocó
        # nada porque..."), así que un doble sin `client_id` reventaba en el
        # camino de aviso -- justo el que se quiere poder testear.
        self.client_id = client_id
        # `nodes/execution.py::_account_context` llavea su caché opcional por
        # `node.pk` -- un doble sin él revienta SOLO cuando un test pasa
        # `account_context_cache` explícito (los que no, nunca tocan esta
        # rama). Default `1`, distinto por test cuando hace falta distinguir.
        self.pk = pk


class FakeNodeQuerySet:
    """Lo mínimo de `graph.nodes` que usan los executors de cuenta: buscar
    los triggers del grafo para heredar su sub-nodo Broker."""

    def __init__(self, nodes=()):
        self._nodes = list(nodes)

    def filter(self, **kwargs):
        return FakeNodeQuerySet([
            n for n in self._nodes if all(getattr(n, k, None) == v for k, v in kwargs.items())
        ])

    def __iter__(self):
        return iter(self._nodes)

    def first(self):
        return self._nodes[0] if self._nodes else None


class FakeStrategy:
    """Los tres campos de `Strategy` que leen los executors: el símbolo que
    opera el grafo, el capital sobre el que se dimensiona una orden, y el
    lado estático al que cae `resolve_trade_side` cuando no hay
    `entry-condition`."""

    def __init__(self, symbol_id="BTCUSDT", capital=10000.0, side="BUY"):
        self.symbol_id = symbol_id
        self.capital = capital
        self.side = side


class FakeGraph:
    def __init__(self, nodes=(), data_broker_account=None, strategy=None):
        self.nodes = FakeNodeQuerySet(nodes)
        self.data_broker_account = data_broker_account
        # Una estrategia por defecto, no `None`: los nodos de órdenes leen
        # `strategy.symbol_id` (desde que el par sale de la estrategia y no
        # de un parámetro por nodo) y `strategy.capital`.
        self.strategy = strategy if strategy is not None else FakeStrategy()


class FakeRun:
    def __init__(self, context_data=None, graph=None, run_mode="manual"):
        self.context_data = context_data if context_data is not None else {}
        # `_execution_broker` lo mira para no colocar NUNCA en el exchange
        # real desde un backtest.
        self.run_mode = run_mode
        # Un grafo vacío por defecto: `_account_context` (nodes/execution.py)
        # busca los `on-candle` del grafo cuando el nodo no tiene sub-nodo
        # Broker propio, y sin esto cualquier test de esos executors reventaba
        # con AttributeError en vez de ejercitar la lógica.
        self.graph = graph if graph is not None else FakeGraph()


def make_state(node_outputs=None, context_data=None) -> ExecutionState:
    return ExecutionState(
        tick=None,
        df=None,
        run=FakeRun(context_data),
        node_outputs=node_outputs or {},
    )
