from __future__ import annotations

from dataclasses import dataclass, field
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


@dataclass
class ExecutionState:
    """Estado de una corrida en curso — mismo espíritu que MarketState en
    app/strategy/types.py, pero a nivel de todo el grafo en vez de una sola
    condición: cada nodo puede leer los outputs ya calculados de nodos
    anteriores (`node_outputs`, por client_id) además del tick/df/contexto.
    `executed_nodes` guarda el WorkflowNode (no solo su resultado) de cada
    nodo ya ejecutado en esta pasada — lo necesita indicator_persistence.py
    para saber type_id/config al persistir."""

    tick: Candle
    df: pd.DataFrame
    run: "WorkflowRun"
    broker: Broker | None = None
    node_outputs: dict[str, NodeExecutionResult] = field(default_factory=dict)
    executed_nodes: dict[int, "WorkflowNode"] = field(default_factory=dict)
