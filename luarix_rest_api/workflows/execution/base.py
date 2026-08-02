from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from workflows.execution.types import ExecutionState, NodeExecutionResult

if TYPE_CHECKING:
    from workflows.models import WorkflowGraph, WorkflowNode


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

    def execute_backtest(self, node: "WorkflowNode", state: ExecutionState) -> NodeExecutionResult:
        """Comportamiento en un pase de BACKTEST. Default: idéntico a
        `execute()` -- la gran mayoría de los nodos (indicadores, lógica,
        gestión de riesgo) no tiene ninguna razón para comportarse distinto
        durante una repetición histórica. `engine.py` llama a este método en
        vez de `execute()` cuando `state.run.run_mode == WorkflowRunMode.BACKTEST`
        (ver el loop de despacho).

        Override SOLO en nodos con un efecto externo real (red, email,
        mensajería, escritura no idempotente) que no debe dispararse durante
        un backtest -- el dato que ese efecto habría escrito/enviado ya
        existe o ya se sabe, así que repetirlo en cada vela es puro
        desperdicio (o, para mensajería, directamente indeseable: nadie
        quiere recibir un Telegram por cada operación histórica de un
        backtest). Ver `nodes/database.py::SaveCandleExecutor` como
        implementación de referencia."""
        return self.execute(node, state)

    def validate(self, node: "WorkflowNode", graph: "WorkflowGraph") -> list[str]:
        """Validación semántica propia de este tipo de nodo, más allá de lo
        genérico ya cubierto por `workflows/execution/validation.py`
        (params/sub-nodos requeridos, tipos de puerto, ciclos). Default: sin
        chequeos extra — override en un executor concreto cuando la
        combinación de `node.config` sea estructuralmente válida pero
        semánticamente sin sentido (ej. un rango de parámetros imposible).
        Llamado por `workflows/execution/compile.py::compile_strategy` antes
        de correr una estrategia (draft/backtest/deploy), nunca durante
        `execute()` en sí."""
        return []
