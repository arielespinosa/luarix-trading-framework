from __future__ import annotations

import uuid

from workflows.models import NodeExecutionLog, NodeExecutionLogStatus, WorkflowRun


def summarize_log_entry(node_type_id: str, output) -> str:
    """Narración corta y legible de lo que produjo un nodo — mismo espíritu
    que `describeOutput()` del lado del frontend (`hooks/useBacktestStream.ts`),
    reusada tanto para `BacktestRun.logs` como para `Strategy.logs`."""
    if node_type_id in ("market-order", "limit-order"):
        return f"Orden {node_type_id.replace('-', ' ')} colocada"
    if node_type_id in ("stop-loss", "take-profit"):
        return f"{node_type_id.replace('-', ' ').capitalize()} calculado en {output}"
    if isinstance(output, list):
        return f"Detectado {len(output)} evento(s) de {node_type_id}"
    return f"{node_type_id}: {output}"


def curate_and_append_logs(run: WorkflowRun, target, field_name: str = "logs") -> None:
    """`NodeExecutionLog` (1 fila por nodo por vela) sigue alimentando el
    streaming en vivo mientras la corrida está activa — pero no se deja
    crecer sin límite: acá se arma una narrativa curada (solo nodos con
    output real, mismo criterio truthy que `_upstream_triggered()`), se
    AGREGA (no reemplaza) a `target.<field_name>`, y se borran las filas de
    esta corrida. Reusado por `PaperBacktestRunner` (una sola vez, al final
    de la corrida) y por `dispatch.py` (una vez por cada pasada de una
    estrategia en vivo, que no tiene un "final" natural).

    Shape unificado `{id, time, level, message}` -- mismo formato que
    `backtesting/execution/run_log.py::append_run_log` usa para el log de
    ciclo de vida de una corrida (inicio, progreso, trades, errores), así
    ambas fuentes conviven en el mismo array cronológico y el frontend las
    renderiza con un solo componente. `level` siempre es "success" acá
    porque solo se curan filas `status=SUCCESS`."""
    if run is None:
        return

    logs_qs = (
        NodeExecutionLog.objects.filter(run=run, status=NodeExecutionLogStatus.SUCCESS)
        .select_related("node")
        .order_by("id")
    )
    new_entries = [
        {
            "id": uuid.uuid4().hex,
            "time": log.tick_time.isoformat() if log.tick_time else None,
            "level": "success",
            "message": f"[{log.node.client_id}] {summarize_log_entry(log.node.type_id, log.output)}",
        }
        for log in logs_qs
        if log.output
    ]
    if new_entries:
        setattr(target, field_name, getattr(target, field_name) + new_entries)
        target.save(update_fields=[field_name])
    NodeExecutionLog.objects.filter(run=run).delete()
