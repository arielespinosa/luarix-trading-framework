from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import pandas as pd
from app.brokers.base import Broker
from app.core.models.market import Candle

if TYPE_CHECKING:
    from workflows.models import WorkflowNode, WorkflowRun


class WorkflowHalt(Exception):
    """Raised by the StopWorkflow executor to halt the current pass immediately.
    Caught by WorkflowEngine.execute() — breaks the node loop and returns the
    current state, so no downstream nodes run."""
    pass


@dataclass
class NodeExecutionResult:
    """Lo que produjo un NodeExecutor.execute(). `context_key` solo importa
    si el nodo tiene un edge saliente hacia un nodo "context" — bajo esa
    clave se acumula `output` en WorkflowRun.context_data (ver engine.py).
    `groups` es opcional: solo lo usan executors cuyo resultado natural es
    una lista de grupos de filas (ej. equal-high/equal-low), cuando `output`
    ya viene aplanado y se pierde qué fila pertenece a qué grupo — ver
    workflows/execution/indicator_persistence.py."""

    output: Any
    context_key: str | None = None
    groups: list[pd.DataFrame] | None = None
    # Cuándo se produjo este resultado, en términos de la pasada que lo generó
    # -- `state.tick.open_time` si hubo tick (mismo valor para TODOS los nodos
    # de esa misma pasada), o el reloj real si no hubo ninguno. Lo setea
    # `engine.py::execute()` una sola vez por nodo, nunca el propio executor
    # -- ver `ExecutionState.pass_time` para el mecanismo completo. `None` en
    # cualquier resultado armado a mano (tests, código previo a este campo)
    # que no pasó por el motor real.
    produced_at: datetime | None = None


@dataclass
class ExecutionState:
    """Estado de una corrida en curso — mismo espíritu que MarketState en
    app/strategy/types.py, pero a nivel de todo el grafo en vez de una sola
    condición: cada nodo puede leer los outputs ya calculados de nodos
    anteriores (`node_outputs`, por client_id) además del tick/df/contexto.
    `executed_nodes` guarda el WorkflowNode (no solo su resultado) de cada
    nodo ya ejecutado en esta pasada — lo necesita indicator_persistence.py
    para saber type_id/config al persistir.

    `tick`/`df` son Optional: un "Execute" sobre un nodo suelto o una
    "Execute Cascade" que no arranca en un trigger no tienen ninguna vela
    real que ofrecer de entrada — el motor las resuelve on-demand (ver
    `WorkflowEngine.execute()`'s `resolve_trigger_data`) recién cuando
    encuentra, dentro del propio pase, un nodo trigger (`on-candle`/
    `on-tick`) que las necesita para hacer su trabajo. Un executor que lea
    `state.tick`/`state.df` sin que nadie se los haya dado explota con un
    `AttributeError` sobre `None`, capturado por el `try/except` genérico
    del loop y logueado como nodo FAILED — comportamiento deseado, no un
    caso a blindar node por nodo."""

    tick: Candle | None
    df: pd.DataFrame | None
    run: "WorkflowRun"
    broker: Broker | None = None
    # ¿Esta pasada puede hablar con el exchange REAL (saldos, órdenes,
    # cancelaciones), o todo va contra el simulador?
    #
    # `False` por defecto, y a propósito: un borrador que se está armando no
    # debe poder mover dinero por accidente. Lo enciende explícitamente el
    # interruptor "Use real broker" del modal de Execute, y siempre un
    # despliegue en vivo (`dispatch.py`). Un backtest NUNCA -- ver
    # `nodes/execution.py::_execution_broker`, que además lo bloquea por
    # `run_mode` aunque este campo llegara en `True`.
    allow_real_broker: bool = False
    node_outputs: dict[str, NodeExecutionResult] = field(default_factory=dict)
    executed_nodes: dict[int, "WorkflowNode"] = field(default_factory=dict)
    # La hora de referencia de ESTA pasada, para que un nodo pueda distinguir
    # "esto llegó recién" de "esto es un resto cacheado de una pasada
    # anterior" (ver `MergeExecutor`) -- `tick.open_time` si hay tick (real
    # o de backtest), o el reloj real si no hay ninguno. `engine.py::execute()`
    # la calcula UNA vez al empezar la pasada y la usa para sellar
    # `NodeExecutionResult.produced_at` de cada nodo que corre en ese mismo
    # loop. `None` por defecto para no romper construcciones directas de
    # `ExecutionState` en tests que no ejercitan este mecanismo.
    pass_time: datetime | None = None
    # Índice en memoria de las aristas del sub-grafo de ESTA pasada, armado
    # una sola vez por `engine.py::execute()` (a partir de `db_edges`, ya
    # select_related en `source_node__type`/`target_node__type`) -- evita
    # que cada nodo dispare su propia query de `node.incoming_edges.all()`/
    # `node.outgoing_edges.all()` (N+1 real y confirmado con profiling:
    # ~30 queries/vela en un grafo de complejidad media contra Supabase
    # remoto -- ver el plan de perf). `None` por defecto para no romper
    # construcciones directas de `ExecutionState` en tests que no pasan por
    # el motor -- `nodes/_shared.py::incoming_edges`/`outgoing_edges` caen a
    # la query real cuando estos son `None`, mismo criterio de fallback que
    # `engine.py::_should_skip_node` ya usaba para `db_edges`.
    edges_by_target: dict[int, list] | None = None
    edges_by_source: dict[int, list] | None = None
    # Historia de velas YA CARGADA en memoria, por `(symbol, timeframe)` --
    # la usa `GetCandlesExecutor` en vez de ir a la BD en cada vela.
    #
    # La historia de un backtest es ESTÁTICA: entre una vela y la siguiente no
    # cambia ni una fila, solo avanza el corte temporal. Aun así, cada
    # `get-candles` disparaba su propio `get_recent_history(limit=500)` contra
    # Postgres en CADA tick -- en el grafo IPDAFractals son 2 nodos, o sea 2
    # consultas remotas y 1.000 filas transferidas por vela, ~1.300 veces por
    # corrida. `PaperBacktestRunner` ahora carga cada `(symbol, timeframe)`
    # una sola vez antes del bucle (a partir de `compile_result.needs`, que ya
    # enumera exactamente qué necesita el grafo) y pasa este diccionario a
    # cada `engine.execute()`, igual que ya hacía con `nodes`/`edges`.
    #
    # Cada DataFrame trae la ventana COMPLETA de la corrida, warm-up incluido;
    # recortar hasta la vela actual es responsabilidad del executor, no de
    # quien llena esta caché. Ver `docs/plans/backtest_perf_plan.md`.
    #
    # `None` (default) = sin precarga, ir a la BD como siempre: es lo que
    # siguen haciendo el camino en vivo, el "Execute" del builder y cualquier
    # test que construya un `ExecutionState` a mano.
    candle_cache: dict[tuple[str, str], pd.DataFrame] | None = None
    # Resolución de "qué cuenta/broker le toca a este nodo" (ver
    # `nodes/execution.py::_account_context`), cacheada por `node.pk`. Esa
    # resolución no cambia entre velas de la misma corrida -- depende solo
    # del cableado del grafo y de `allow_real_broker`, ambos estáticos
    # durante un run. Sin este caché, Balance/Open Orders/Cancel Orders
    # repetían, EN CADA VELA, hasta dos queries remotas cada uno (buscar el
    # sub-nodo Broker de este nodo, y si no hay, el del trigger) -- confirmado
    # con profiling contra Supabase remoto (ver `docs/plans/backtest_perf_plan.md`).
    # `None` (default) = sin caché, resolver siempre -- camino en vivo y
    # "Execute" del builder, sin cambios.
    account_context_cache: dict[int, tuple] | None = None
