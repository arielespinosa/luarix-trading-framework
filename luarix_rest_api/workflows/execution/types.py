from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pandas as pd
from app.brokers.base import Broker
from app.core.models.market import Candle

if TYPE_CHECKING:
    from workflows.models import WorkflowRun


@dataclass
class NodeExecutionResult:
    """Lo que produjo un NodeExecutor.execute(). `context_key` solo importa
    si el nodo tiene un edge saliente hacia un nodo "context" — bajo esa
    clave se acumula `output` en WorkflowRun.context_data (ver engine.py)."""

    output: Any
    context_key: str | None = None


@dataclass
class ExecutionState:
    """Estado de una corrida en curso — mismo espíritu que MarketState en
    app/strategy/types.py, pero a nivel de todo el grafo en vez de una sola
    condición: cada nodo puede leer los outputs ya calculados de nodos
    anteriores (`node_outputs`, por client_id) además del tick/df/contexto."""

    tick: Candle
    df: pd.DataFrame
    run: "WorkflowRun"
    broker: Broker | None = None
    node_outputs: dict[str, NodeExecutionResult] = field(default_factory=dict)
