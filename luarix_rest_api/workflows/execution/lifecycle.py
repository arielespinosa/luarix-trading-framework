from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils import timezone

from indicators.models import DetectionRun, DetectionRunStatus
from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.execution.compile import compile_strategy
from workflows.execution.dispatch import discard_execution_broker, dispatch_on_start
from workflows.execution.engine import WorkflowEngine
from workflows.execution.paperbroker_sim import discard_test_broker
from workflows.models import (
    WorkflowDeployment,
    WorkflowDeploymentAction,
    WorkflowGraphSnapshot,
    WorkflowGraphSnapshotReason,
    WorkflowGraphStatus,
    WorkflowRunMode,
)

if TYPE_CHECKING:
    from workflows.models import WorkflowGraph

# Ventana de lookback que compile_strategy verifica/completa antes de un
# deploy real -- mismo criterio "500 velas recientes" que el resto del
# sistema ya usa por defecto (ver node_execution.py's _COMPILE_LOOKBACK_CANDLES).
# No hay un rango "X-Y" real para un deploy (a diferencia de un backtest) --
# es simplemente "suficiente historial reciente para que los indicadores
# arranquen calientes cuando llegue el primer tick en vivo".
_DEPLOY_COMPILE_LOOKBACK_CANDLES = 500


def _record_deployment(graph, action, performed_by, validation_errors, resulting_run=None, snapshot=None):
    WorkflowDeployment.objects.create(
        graph=graph, action=action, performed_by=performed_by,
        validation_errors=validation_errors, resulting_run=resulting_run, snapshot=snapshot,
    )


def _deploy_compile_lookback(graph: "WorkflowGraph"):
    """`(start, end)` para `compile_strategy` en un deploy real -- basado en
    el timeframe del primer trigger `on-candle` del grafo (o "4h" si no hay
    ninguno, mismo default que `node_execution.py`). Una sola ventana
    aplicada a TODAS las necesidades de velas del grafo, misma
    simplificación deliberada que el modo draft."""
    import pandas as pd

    from core.choices import TIMEFRAME_PANDAS_FREQ

    trigger = graph.nodes.filter(type_id="on-candle").first()
    timeframe = (trigger.config.get("timeframe") if trigger else None) or "4h"
    now = timezone.now()
    lookback = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[timeframe]) * _DEPLOY_COMPILE_LOOKBACK_CANDLES
    return now - lookback, now


def _deploy_or_resume(graph: "WorkflowGraph", action: str, performed_by=None) -> list[str]:
    """Núcleo compartido de deploy()/resume() — misma transición de estado
    en ambos casos (compilar, crear active_run si falta, pasar a LIVE), la
    única diferencia real es qué `action` queda auditado en
    WorkflowDeployment. Idempotente en `active_run`: no arranca uno nuevo si
    ya existe Y ya es un run real (así resume() no pierde el contexto
    acumulado). Un `active_run` en modo `MANUAL` (creado por pruebas
    manuales de nodos en el builder mientras el grafo estaba en draft --
    ver `workflows/viewsets/node_execution.py`) NO cuenta como "ya existe"
    para efectos de disparar "On Start": sigue siendo un deploy fresco, solo
    que asciende ese mismo run a `ON_CANDLE` en vez de crear uno nuevo,
    conservando el contexto de las pruebas (coherente con la regla de que
    todo se va acumulando).

    El `active_run` se crea/reusa ANTES de compilar (no después de validar,
    como antes) -- así ya existe un `run.pk` al que `compile_strategy` puede
    transmitir progreso en vivo (`ws://.../ws/workflow_run/{run_id}/`)
    mientras compila. Si la compilación falla, el run NO se asciende a
    `ON_CANDLE` ni el grafo pasa a `LIVE` -- se queda como estaba (en
    `MANUAL` si ya existía de pruebas de borrador, o recién creado en
    `MANUAL` si no había ninguno)."""
    is_fresh_run = graph.active_run_id is None or graph.active_run.run_mode != WorkflowRunMode.ON_CANDLE
    if graph.active_run_id is None:
        graph.active_run = WorkflowEngine(graph).start_run(WorkflowRunMode.MANUAL)
        graph.save(update_fields=["active_run"])
    run = graph.active_run

    start, end = _deploy_compile_lookback(graph)
    compile_result = compile_strategy(
        graph,
        WorkflowRunMode.ON_CANDLE,
        start=start,
        end=end,
        on_progress=lambda step, status, message=None: broadcast_workflow_run_event(
            run.pk, "workflow_compile", {"step": step, "status": status, "message": message}
        ),
    )
    if not compile_result.ok:
        _record_deployment(graph, action, performed_by, compile_result.errors)
        return compile_result.errors

    if compile_result.warnings:
        # El despliegue SIGUE (son avisos, no errores -- ver
        # `compile.py::coverage_blocks`), pero quedan registrados en el
        # `WorkflowDeployment` y en el log de la estrategia. Sin esto, "arrancó
        # con menos calentamiento del ideal" sería una decisión invisible: el
        # grafo pasaría a LIVE sin que nadie sepa que sus indicadores empiezan
        # fríos.
        _record_deployment(graph, action, performed_by, compile_result.warnings)
        for aviso in compile_result.warnings:
            broadcast_workflow_run_event(run.pk, "workflow_compile", {
                "step": "warning", "status": "ok", "message": aviso,
            })

    if is_fresh_run:
        graph.active_run.run_mode = WorkflowRunMode.ON_CANDLE
        graph.active_run.save(update_fields=["run_mode"])
    graph.status = WorkflowGraphStatus.LIVE
    graph.save(update_fields=["status", "active_run"])

    if is_fresh_run:
        # "On Start" fires exactly once per fresh deploy -- never on a
        # resume() that reuses an existing active_run, since resuming is
        # continuing, not starting again.
        dispatch_on_start(graph, graph.active_run)

    snapshot = WorkflowGraphSnapshot.objects.create_from_graph(
        graph, reason=WorkflowGraphSnapshotReason.DEPLOY, created_by=performed_by
    )
    _record_deployment(graph, action, performed_by, [], resulting_run=graph.active_run, snapshot=snapshot)
    broadcast_workflow_run_event(graph.active_run_id, "workflow_status", {"status": WorkflowGraphStatus.LIVE})
    return []


def deploy(graph: "WorkflowGraph", performed_by=None) -> list[str]:
    """Pasa el grafo a LIVE si pasa la validación mínima; si no, lo deja
    donde estaba y devuelve los errores encontrados."""
    return _deploy_or_resume(graph, WorkflowDeploymentAction.DEPLOY, performed_by)


def pause(graph: "WorkflowGraph", performed_by=None) -> None:
    """Deja de procesar velas nuevas (dispatch_candle ya no lo encuentra) —
    `active_run` se queda vivo, no se pierde el contexto acumulado."""
    graph.status = WorkflowGraphStatus.PAUSED
    graph.save(update_fields=["status"])
    _record_deployment(graph, WorkflowDeploymentAction.PAUSE, performed_by, [], resulting_run=graph.active_run)
    broadcast_workflow_run_event(graph.active_run_id, "workflow_status", {"status": WorkflowGraphStatus.PAUSED})


def resume(graph: "WorkflowGraph", performed_by=None) -> list[str]:
    """Vuelve a LIVE — re-valida por si el grafo cambió mientras estaba
    pausado. `active_run` ya existe (deploy() es idempotente), así que el
    contexto acumulado antes de pausar sigue disponible."""
    return _deploy_or_resume(graph, WorkflowDeploymentAction.RESUME, performed_by)


def stop(graph: "WorkflowGraph", performed_by=None) -> None:
    """Vuelve a DRAFT y cierra `active_run` (SUCCESS) — a diferencia de
    `pause`, esto sí termina la corrida: un `deploy()` posterior arranca un
    `active_run` nuevo, con contexto vacío. Los DetectionRun (elementos SMC
    persistidos, ver indicator_persistence.py) de este run se cierran acá
    también, mismo momento — `pause()` no los toca, igual que no toca
    `active_run`."""
    stopped_run_id = graph.active_run_id
    if graph.active_run_id is not None:
        WorkflowEngine(graph).finish_run(graph.active_run)
        DetectionRun.objects.filter(
            workflow_run=graph.active_run, status=DetectionRunStatus.RUNNING
        ).update(status=DetectionRunStatus.SUCCESS, finished_at=timezone.now())
        graph.active_run = None
    graph.status = WorkflowGraphStatus.DRAFT
    graph.save(update_fields=["status", "active_run"])
    discard_execution_broker(graph.pk)
    if stopped_run_id is not None:
        # Leftover simulated broker state from `paperbroker` sub-node
        # testing (see `paperbroker_sim.py`) must not leak into whatever
        # `active_run` gets created next -- same cleanup moment as
        # `discard_execution_broker` above, just keyed by run instead of
        # graph.
        discard_test_broker(stopped_run_id)
    _record_deployment(graph, WorkflowDeploymentAction.STOP, performed_by, [])
    if stopped_run_id is not None:
        broadcast_workflow_run_event(stopped_run_id, "workflow_status", {"status": WorkflowGraphStatus.DRAFT})
