from __future__ import annotations

import json
import uuid

from django.utils import timezone

from workflows.execution.broadcast import broadcast_workflow_run_event
from workflows.models import NodeExecutionLog, NodeExecutionLogStatus, WorkflowRun

# Cuántas entradas recientes de `Strategy.logs` se revisan para deduplicar un
# aviso de validación repetido (ver `append_validation_logs`).
VALIDATION_DEDUP_WINDOW = 50


# Un renglón de log tiene que caber en un renglón, pero recortar más corto
# convierte cualquier registro real en inútil.
MAX_LOG_PREVIEW = 240

# Tope de lo que se guarda/transmite como `output` de un nodo en BACKTEST.
# Generoso a propósito -- 8x lo que `_compact` llega a mostrar -- para que
# quepa entero cualquier output normal y solo se recorten los patológicos.
MAX_BACKTEST_OUTPUT_CHARS = 2000

# A partir de cuántos elementos una lista dentro de un output se reemplaza por
# su recuento. Un nodo `get-candles` devuelve 500 velas: eso son ~50 KB por
# fila de `NodeExecutionLog`, guardados 1.764 veces en una sola corrida (85 MB
# medidos) para producir un renglón de 240 caracteres que `_compact` iba a
# truncar de todos modos.
MAX_BACKTEST_LIST_ITEMS = 5

# Nodos cuyo log NUNCA se recorta: son los que explican POR QUÉ la estrategia
# hizo o dejó de hacer algo. Recortarlos deja un registro que no sirve para
# decidir nada -- que es justo lo que el usuario pidió evitar: "los de
# decisión, como if, weighted-score y esos, sí debo verlos para saber cómo
# está decidiendo la estrategia".
#
# Lo que SÍ se recorta cuando sobra volumen son los indicadores y detectores
# (EMA, RSI, estocástico, order blocks, divergencias...): producen una línea
# por vela y por nodo, y su valor puntual no explica ninguna decisión por sí
# solo -- ya llega resumido al `weighted-score` y al `if` que sí se conservan.
ALWAYS_KEPT_NODE_TYPES = frozenset({
    # Decisión y control de flujo
    "if", "if-else", "weighted-score", "numeric-threshold",
    "stop-workflow", "merge", "flow-join",
    # Estructura que decide la dirección
    "structure-trend",
    # Órdenes y gestión de posición
    "market-order", "limit-order", "stop-loss", "take-profit",
    "cancel-all-orders", "open-orders", "open-positions", "balance",
    # Guardas de riesgo
    "fractal", "max-trades", "max-filled-operations",
    # Salida explícita del usuario
    "log", "assert", "debug-log", "print", "inspector", "breakpoint",
})

# Tope de entradas RECORTABLES que `curate_and_append_logs` vuelca en
# `BacktestRun.logs`/`Strategy.logs`. Los FALLOS y los nodos de
# `ALWAYS_KEPT_NODE_TYPES` quedan siempre fuera del tope.
MAX_CURATED_ENTRIES = 2000

# Por encima de esto, el lote curado NO se manda entrada por entrada al
# WebSocket -- se lee por REST al recargar.
MAX_BROADCAST_ENTRIES = 200


def shrink_output_for_log(output):
    """El `output` de un nodo, recortado a algo que quepa en un log.

    Solo se usa en BACKTEST, donde el mismo nodo escribe una fila por vela y
    los volúmenes dejan de ser anecdóticos. El caso real que lo motivó: la
    corrida 129 (894 velas) dejó 29.346 filas de `NodeExecutionLog` con
    **87 MB** de `output` acumulado, 85 MB de ellos de los dos `get-candles`.
    `curate_and_append_logs`, al final de la corrida, intentaba traerse todo
    eso en una sola consulta contra Supabase y moría con
    `statement timeout` -- después de que el backtest ya hubiera terminado y
    persistido sus resultados. Ver `docs/plans/backtest_perf_plan.md`.

    Recorta CONSERVANDO la forma: un dict sigue siendo un dict con sus mismas
    claves, y solo las listas largas se cambian por un marcador que dice
    cuántos elementos había. Eso importa porque `summarize_log_entry` lee
    claves concretas por tipo de nodo (`side`, `price`, `exchange_order_id`,
    ...) para narrar la línea; aplanar el output a un string rompería esas
    narraciones. Un marcador que dice "500 elementos" tampoco miente: es
    exactamente lo que un log tiene que decir.
    """
    if isinstance(output, dict):
        recortado = {
            clave: (
                f"<{len(valor)} elementos omitidos>"
                if isinstance(valor, list) and len(valor) > MAX_BACKTEST_LIST_ITEMS
                else valor
            )
            for clave, valor in output.items()
        }
    elif isinstance(output, list) and len(output) > MAX_BACKTEST_LIST_ITEMS:
        recortado = output[:MAX_BACKTEST_LIST_ITEMS] + [f"<{len(output) - MAX_BACKTEST_LIST_ITEMS} más omitidos>"]
    else:
        recortado = output

    # Segunda pasada por tamaño: cubre lo que la primera no vio (un dict con
    # muchas claves, listas anidadas, un string enorme).
    try:
        texto = json.dumps(recortado, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return _compact(recortado)
    if len(texto) <= MAX_BACKTEST_OUTPUT_CHARS:
        return recortado
    return texto[: MAX_BACKTEST_OUTPUT_CHARS - 1] + "…"


def _compact(value) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= MAX_LOG_PREVIEW else text[: MAX_LOG_PREVIEW - 1] + "…"


def summarize_log_entry(node_type_id: str, output) -> str:
    """Narración corta y legible de lo que produjo un nodo — mismo espíritu
    que `describeOutput()` del lado del frontend (`hooks/useBacktestStream.ts`),
    reusada tanto para `BacktestRun.logs` como para `Strategy.logs`."""
    # `output is None` == el nodo corrió pero su gate estaba cerrado (todos
    # los executors con gate devuelven `NodeExecutionResult(output=None)`
    # cuando no disparan). Tiene que ir ANTES de las plantillas por tipo: sin
    # esto, un limit-order que NO colocó nada se narraba igual que uno que sí
    # ("Orden limit order colocada"), porque esa frase no miraba el output --
    # exactamente el mensaje que hacía creer que una orden se había colocado
    # con el IF en False. `is None` y no `not output` a propósito: un
    # weighted-score en 0.0 o un numeric-threshold en False sí produjeron un
    # resultado real y hay que mostrarlo.
    if output is None:
        return f"{node_type_id}: no disparó (sin salida)"
    if node_type_id in ("market-order", "limit-order"):
        # REGLA: un log dice QUÉ pasó, con los números. "Orden limit order
        # colocada" -- lo que había acá antes -- no dice ni el par, ni el
        # lado, ni la cantidad, ni el precio, ni el id que devolvió el
        # broker... teniendo los seis campos delante, en `output`
        # (`{exchange_order_id, quantity, side, price, market, symbol}`, ver
        # `MarketOrderExecutor`/`LimitOrderExecutor`). Era imposible saber si
        # la orden había salido al exchange o al simulador, ni con qué
        # tamaño. Ver `docs/plans/bugs.md`.
        if isinstance(output, dict):
            kind = node_type_id.replace("-", " ")
            side = str(output.get("side", "?")).upper()
            price = output.get("price")
            price_text = f"{price:.6g}" if isinstance(price, (int, float)) else str(price)
            order_id = output.get("exchange_order_id") or "sin id"
            return (
                f"{kind}: {output.get('symbol', '?')} {side} "
                f"qty={output.get('quantity', '?')} @ {price_text} "
                f"({output.get('market', '?')}) — id={order_id}"
            )
        return f"{node_type_id}: {_compact(output)}"
    if node_type_id in ("stop-loss", "take-profit"):
        label = node_type_id.replace("-", " ").capitalize()
        # Desde que estos nodos guardan un PLAN en vez de un precio (ver
        # `workflows/execution/exit_levels.py`), el número que se enseña acá
        # es una ESTIMACIÓN sobre el cierre actual: el precio definitivo sale
        # cuando la entrada llena. Decirlo en el log evita justo la lectura
        # equivocada de antes -- "el TP quedó en 64510" cuando la entrada
        # todavía ni existía.
        if isinstance(output, dict) and "preview" in output:
            preview = output["preview"]
            preview_text = f"{preview:.2f}" if isinstance(preview, (int, float)) else str(preview)
            return f"{label} armado ({output.get('kind', 'percent')} {output.get('value')}) — ≈{preview_text} al cierre actual, se fija al llenar la entrada"
        return f"{label} calculado en {output}"
    if node_type_id in ("if", "if-else") and isinstance(output, dict):
        # Un IF es el nodo que DECIDE si la estrategia opera o se queda
        # quieta, así que su log tiene que decir con qué números decidió, no
        # solo que decidió. `IfExecutor` ya arma `conditions` como una lista
        # de "<izq> <operador> <der> -> <resultado>" -- exactamente lo que
        # hace falta para entender qué cortó el flujo; lo que faltaba era una
        # plantilla que la sacara a la superficie. Sin esto, la salida caía
        # al genérico `_compact()`, que trunca a 240 caracteres y en la
        # práctica se los comía el dict `upstream` que va detrás.
        veredicto = "PASA" if output.get("result") else "CORTA"
        condiciones = output.get("conditions") or []
        detalle = f" [{output.get('logic', 'and')}] " .join(str(c) for c in condiciones) if condiciones else "sin condiciones"
        return f"if -> {veredicto}: {detalle}"
    if node_type_id == "weighted-score":
        # El output es el número pelado (ver `WeightedScoreExecutor`), y sin
        # plantilla propia se narraba como un escalar suelto sin decir qué
        # es. Es el valor contra el que después compara el IF de entrada.
        return f"weighted-score: {output} puntos"
    if node_type_id == "performance-timer":
        return f"Performance timer: {output}s elapsed"
    if node_type_id == "log" and isinstance(output, dict):
        level = output.get("level", "info")
        message = output.get("message", str(output))
        return f"[{level.upper()}] {message}"
    if node_type_id == "balance" and isinstance(output, list):
        if not output:
            return "balance: sin saldos"
        return "balance: " + ", ".join(f"{r.get('asset')}: {r.get('amount')}" for r in output)
    if isinstance(output, list):
        # "Lista vacía" y no "0 evento(s)": que un detector no encuentre nada
        # y que un nodo de cuenta no tenga órdenes se leen igual con la frase
        # de antes, y son cosas distintas de mirar en un log.
        if not output:
            return f"{node_type_id}: lista vacía"
        return f"{node_type_id}: {len(output)} — {_compact(output[0] if len(output) == 1 else output)}"
    if isinstance(output, dict):
        # Antes caía al `f"{tipo}: {output}"` de abajo, que imprime el `repr`
        # de Python con comillas simples; el JSON compacto es lo mismo pero
        # legible y copiable.
        return f"{node_type_id}: {_compact(output)}"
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
    renderiza con un solo componente. Se curan tanto filas `SUCCESS`
    (`level: "success"`, narradas vía `summarize_log_entry`) como `FAILED`
    (`level: "error"`, narradas con `error_message` tal cual) -- antes solo
    se curaban las exitosas y las fallidas se borraban en silencio, así que
    un `AssertExecutor` (o cualquier otro nodo) fallando nunca llegaba al
    tab "Logs". El frontend ya soporta `level: "error"` sin cambios
    (`ServerLogLevel`)."""
    if run is None:
        return

    def _normalize_level(level: str) -> str:
        if not level:
            return "info"
        lvl = level.lower()
        if lvl in ("success", "ok", "passed"):
            return "success"
        if lvl in ("warn", "warning"):
            return "warning"
        if lvl in ("err", "error", "failed", "failure"):
            return "error"
        if lvl in ("normal", "info", "debug"):
            return "info" if lvl == "debug" else lvl
        return "info"

    logs_qs = (
        NodeExecutionLog.objects.filter(
            run=run, status__in=[NodeExecutionLogStatus.SUCCESS, NodeExecutionLogStatus.FAILED]
        )
        .select_related("node")
        .order_by("id")
        # `.iterator()` y no la evaluación normal del queryset: esto puede ser
        # decenas de miles de filas y antes se materializaban TODAS en memoria
        # de una sola vez. En la corrida 129 (894 velas, 29.346 filas) esa
        # única consulta murió con `statement timeout` contra Supabase, y se
        # llevó por delante un backtest que ya había terminado bien.
        .iterator(chunk_size=500)
    )
    new_entries = []
    omitidas = 0
    recortables = 0
    for log in logs_qs:
        # Tope duro de entradas curadas. Sin él, una corrida larga genera una
        # entrada por nodo y por vela -- 23.611 en la corrida 129 -- que van a
        # parar a un JSONField y, una por una, al WebSocket. Eso no es un log
        # que nadie pueda leer: es lo que hacía reventar la pestaña del
        # navegador. Los FALLOS nunca se recortan (son los que importan); lo
        # que se acota son los éxitos.
        es_decisivo = (
            log.status == NodeExecutionLogStatus.FAILED
            or getattr(log.node, "type_id", None) in ALWAYS_KEPT_NODE_TYPES
        )
        if recortables >= MAX_CURATED_ENTRIES and not es_decisivo:
            omitidas += 1
            continue
        if not es_decisivo:
            recortables += 1
        entry_time = log.tick_time.isoformat() if getattr(log, "tick_time", None) else timezone.now().isoformat()
        if log.status == NodeExecutionLogStatus.FAILED:
            level = _normalize_level("error")
            new_entries.append({
                "id": uuid.uuid4().hex,
                "time": entry_time,
                "level": level,
                "node_client_id": getattr(log.node, "client_id", None),
                "message": f"[{log.node.client_id}] {log.error_message}",
            })
        elif log.output:
            level = _normalize_level("success")
            new_entries.append({
                "id": uuid.uuid4().hex,
                "time": entry_time,
                "level": level,
                "node_client_id": getattr(log.node, "client_id", None),
                "message": f"[{log.node.client_id}] {summarize_log_entry(log.node.type_id, log.output)}",
            })
    if omitidas:
        # Un log que se recorta tiene que DECIR que se recortó, y cuánto --
        # si no, parece que la corrida hizo menos de lo que hizo.
        new_entries.append({
            "id": uuid.uuid4().hex,
            "time": timezone.now().isoformat(),
            "level": "info",
            "node_client_id": None,
            "message": (
                f"[logs] Se omitieron {omitidas} líneas de indicadores/detectores por superar el "
                f"tope de {MAX_CURATED_ENTRIES} por corrida (producen una por vela y por nodo). "
                f"Se conservan TODOS los fallos y todos los nodos de decisión "
                f"(if, weighted-score, órdenes, guardas de riesgo)."
            ),
        })
    if new_entries:
        setattr(target, field_name, getattr(target, field_name) + new_entries)
        target.save(update_fields=[field_name])
        # Un `group_send` por entrada eran 23.611 publicaciones a Redis
        # seguidas al terminar una corrida. Con el tope de arriba esto ya está
        # acotado, pero además se salta cuando el lote es grande: quien mira
        # esos logs los recibe igual por REST al recargar (`BacktestRun.logs`
        # acaba de guardarse arriba), y el WS es para novedades en vivo, no
        # para volcar un histórico entero de golpe.
        if len(new_entries) <= MAX_BROADCAST_ENTRIES:
            for entry in new_entries:
                broadcast_workflow_run_event(run.pk, "workflow_log", entry)
    NodeExecutionLog.objects.filter(run=run).delete()


def _validation_entry_id(level: str, message: str) -> str:
    """Id ESTABLE (no un uuid random) derivado del contenido -- así el MISMO
    problema sin resolver produce el MISMO id en cada guardado/autosave,
    dejando que tanto la deduplicación acá (por ventana reciente) como la
    del cliente (`run-store.ts::applyServerLog`, que ya ignora un id
    repetido) funcionen sin coordinación extra."""
    return uuid.uuid5(uuid.NAMESPACE_OID, f"{level}:{message}").hex


def append_validation_logs(strategy, results: list[dict]) -> list[dict]:
    """Persiste los resultados de `workflows.execution.validation
    .validate_graph_health` a `Strategy.logs` -- mismo shape `{id, time,
    level, message}` que `curate_and_append_logs`, pero sin un `WorkflowRun`
    (un grafo recién guardado puede no tener uno activo todavía), así que
    escribe directo a `strategy.logs`, mismo patrón que
    `strategies/tasks.py` ya usa para mutar ese campo fuera de un run.

    Devuelve el shape COMPLETO (`{id, time, level, message}` por cada
    resultado de `results`, con id estable) para que el caller lo use tal
    cual en la respuesta HTTP -- pero solo AGREGA a `strategy.logs` (con
    broadcast) las entradas cuyo id no esté ya entre las últimas
    `VALIDATION_DEDUP_WINDOW`, para no apilar el mismo aviso sin resolver en
    cada guardado/autosave."""
    if not results:
        return []

    now = timezone.now().isoformat()
    def _normalize_level(level: str) -> str:
        if not level:
            return "info"
        lvl = level.lower()
        if lvl in ("success", "ok", "passed"):
            return "success"
        if lvl in ("warn", "warning"):
            return "warning"
        if lvl in ("err", "error", "failed", "failure"):
            return "error"
        if lvl in ("normal", "info", "debug"):
            return "info" if lvl == "debug" else lvl
        return "info"

    entries = [
        {"id": _validation_entry_id(r["level"], r["message"]), "time": now, "level": _normalize_level(r["level"]), "message": r["message"]}
        for r in results
    ]

    recent_ids = {entry["id"] for entry in strategy.logs[-VALIDATION_DEDUP_WINDOW:]}
    new_entries = [e for e in entries if e["id"] not in recent_ids]
    if new_entries:
        strategy.logs = strategy.logs + new_entries
        strategy.save(update_fields=["logs"])
    return entries
