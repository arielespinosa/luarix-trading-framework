from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from workflows.execution.types import ExecutionState, NodeExecutionResult

if TYPE_CHECKING:
    from workflows.models import WorkflowNode


class NodeExecutor(ABC):
    """Una acción real que un tipo de nodo ejecuta — análogo a
    StrategyCondition (app/strategy/base.py) pero para el motor de
    workflows: NodeDefinition/WorkflowNode son catálogo/configuración
    (datos), esto es el comportamiento (código). Se busca por
    `type_key` == WorkflowNode.type_id (ver registry.py)."""

    type_key: str
    context_key: str | None = None

    @abstractmethod
    def execute(self, node: "WorkflowNode", state: ExecutionState) -> NodeExecutionResult: ...
