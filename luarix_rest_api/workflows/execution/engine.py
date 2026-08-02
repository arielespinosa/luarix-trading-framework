from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
from datetime import datetime

import pandas as pd
from app.brokers.base import Broker
from app.core.models.market import Candle
from django.utils import timezone

from workflows.execution import nodes  # noqa: F401  (puebla el registro de NodeExecutor)
from workflows.execution.graph_utils import reachable_from
from workflows.execution.nodes._shared import gate_port_ids
from workflows.execution.registry import get_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult, WorkflowHalt
from workflows.models import (
    NodeErrorPolicy,
    NodeExecutionLog,
    NodeExecutionLogStatus,
    WorkflowGraph,
    WorkflowNode,
    WorkflowRun,
    WorkflowRunMode,
    WorkflowRunStatus,
)


#-- Dónde viven, entre pasadas, los outputs ya calculados de cada nodo.
#--
#-- En vivo/draft van dentro de `WorkflowRun.context_data`, o sea PERSISTIDOS:
#-- hace falta, porque cada "Execute" del builder llega en un request HTTP
#-- distinto y necesita releer de la BD lo que produjeron los nodos de arriba.
#--
#-- En BACKTEST no hace falta y sale carísimo. La corrida entera comparte UN
#-- solo objeto `WorkflowRun` en memoria (`PaperBacktestRunner.workflow_run`,
#-- pasado a cada `engine.execute()`), así que el diccionario en RAM ya cumple
#-- exactamente la misma función entre velas. Persistirlo significaba un
#-- UPDATE por vela de un jsonb que, medido en la BD real, era
#-- **184 KB de los cuales 182 KB (99,2%) eran esto** -- y de esos, 178 KB
#-- eran las 500 velas de cada nodo `get-candles` serializadas, o sea las
#-- mismas filas que se acababan de leer de esa misma base de datos. Unos
#-- 240 MB de JSON empujados a un Postgres remoto por corrida.
#--
#-- Ver `docs/plans/backtest_perf_plan.md` (A1).
_CACHED_OUTPUTS_KEY = "__cached_outputs__"
_CACHED_PRODUCED_AT_KEY = "__cached_outputs_produced_at__"


def _backtest_cache(run) -> tuple[dict, dict]:
    """Los dos diccionarios en memoria de un run de backtest, creados al
    vuelo la primera vez. Colgados del propio objeto `WorkflowRun`, que vive
    toda la corrida -- misma vida útil que tenía `context_data`, sin la BD."""
    store = getattr(run, "_backtest_cached_outputs", None)
    if store is None:
        store = ({}, {})
        run._backtest_cached_outputs = store
    return store


def _cached_outputs_for_read(run) -> tuple[dict, dict]:
    """Lo ya calculado en pasadas anteriores, para sembrar `state.node_outputs`.

    Se sigue sembrando en TODOS los modos, backtest incluido: hay
    comportamiento que depende de ello -- `MergeExecutor` compara
    `produced_at` contra `pass_time` justamente para distinguir "esto llegó en
    esta pasada" de "esto es un resto de la anterior", y un
    `{{ $node["x"].json.y }}` cuyo nodo no corrió en esta pasada resuelve
    contra el valor cacheado. Lo único que cambia con A1 es DÓNDE se guarda,
    nunca QUÉ se ve."""
    # `getattr` y no `run.run_mode` a secas: varios tests construyen runs
    # falsos con solo lo que su executor mira, y un `AttributeError` acá los
    # rompería sin que tengan nada que ver con el cacheo.
    if getattr(run, "run_mode", None) == WorkflowRunMode.BACKTEST:
        return _backtest_cache(run)
    return (
        run.context_data.get(_CACHED_OUTPUTS_KEY, {}),
        run.context_data.get(_CACHED_PRODUCED_AT_KEY, {}),
    )


def _cached_outputs_for_write(run) -> tuple[dict, dict]:
    """Los mismos dos diccionarios, listos para escribir. En backtest son los
    de memoria; en el resto, los de `context_data` (que el `run.save()` de
    después persiste, exactamente igual que siempre)."""
    if getattr(run, "run_mode", None) == WorkflowRunMode.BACKTEST:
        return _backtest_cache(run)
    return (
        run.context_data.setdefault(_CACHED_OUTPUTS_KEY, {}),
        run.context_data.setdefault(_CACHED_PRODUCED_AT_KEY, {}),
    )


class WorkflowEngine:
    """Ejecuta la sub-red de un WorkflowGraph alcanzable desde UN trigger_node
    concreto (no el grafo completo — otras ramas/otros triggers del mismo
    grafo no se tocan, igual que n8n).

    `start_run`/`execute`/`finish_run` están separados a propósito: un
    WorkflowRun puede recibir MUCHAS pasadas de `execute()` a lo largo de su
    vida (una por vela, mientras el grafo está desplegado, o una por vela de
    un backtest completo — ver runner.py) y el contexto (`context_data`) debe
    acumularse entre pasadas, no resetearse en cada una."""

    def __init__(self, graph: WorkflowGraph):
        self.graph = graph

    def start_run(self, run_mode: str) -> WorkflowRun:
        return WorkflowRun.objects.create(
            graph=self.graph, run_mode=run_mode, status=WorkflowRunStatus.RUNNING, started_at=timezone.now()
        )

    def execute(
        self,
        run: WorkflowRun,
        trigger_node: WorkflowNode | None,
        tick: Candle | None,
        df: pd.DataFrame | None,
        broker: Broker | None = None,
        stop_at_pk: int | None = None,
        mode: str = "cascade",
        target_node_pk: int | None = None,
        edges: list | None = None,
        nodes: list | None = None,
        resolve_trigger_data: Callable[[WorkflowNode], tuple[Candle, pd.DataFrame]] | None = None,
        allow_real_broker: bool = False,
        candle_cache: dict[tuple[str, str], pd.DataFrame] | None = None,
        account_context_cache: dict[int, tuple] | None = None,
    ) -> ExecutionState:
        """Una pasada sobre un `run` ya existente.

        `mode="cascade"`: sin `target_node_pk`, sub-red alcanzable desde
            `trigger_node` (comportamiento histórico, usado por dispatch.py/
            paper_runner.py/manual_run.py). CON `target_node_pk`, sub-red
            alcanzable desde ESE nodo hacia adelante (Execute Cascade real:
            "este nodo y lo que sigue", nunca sus ancestros/hermanos).
        `mode="single"`: ejecuta UN nodo (`target_node_pk`) reusando outputs
            cacheados de sus upstreams (Execute aislado para debug).
        `mode="up_to"`: sub-red alcanzable desde `trigger_node`, truncada en
            `stop_at_pk` (Execute Up To: raíz → nodo, inclusive).

        `tick`/`df` pueden ser `None` — no se premedita si esta pasada
        necesita datos de mercado reales: `resolve_trigger_data`, si se
        pasa, se invoca perezosamente DENTRO del loop, justo antes de correr
        cualquier nodo trigger (`type.category_id == "events"`) que todavía
        no tenga `state.tick` — sea el nodo raíz de un `up_to`, el propio
        nodo clickeado en `single`/`cascade`, o cualquier otro trigger que
        aparezca más abajo en el camino. Los callers que ya traen un tick
        real de entrada (dispatch.py, paper_runner.py, manual_run.py) nunca
        pasan este callback y no ven ningún cambio de comportamiento.

        Muta `run.context_data` in-place (con su propio save al final) y agrega
        NodeExecutionLog. No crea ni cierra el WorkflowRun. Los outputs de cada
        nodo ejecutado se guardan por client_id para reuso en pasadas
        posteriores -- en `run.context_data["__cached_outputs__"]` (persistido)
        salvo en BACKTEST, donde viven solo en memoria; ver
        `_cached_outputs_for_read`/`_cached_outputs_for_write`, que es lo único
        que cambia entre modos (QUÉ se ve es idéntico, cambia DÓNDE se guarda).
        `edges` (opcional) — lista de `WorkflowEdge` ya traída por el
        caller (ej. `WorkflowNodeExecuteView`, que ya la necesita para
        resolver el trigger antes de llamar acá) — si se pasa, evita que
        `execute()` dispare su propia query idéntica (`self.graph.edges.all()`)
        por segunda vez en el mismo request. Ver el plan de perf.

        `nodes` (opcional) — mismo criterio que `edges`, para
        `self.graph.nodes.select_related("type").all()`. A diferencia de
        `edges`, ANTES no existía forma de evitar esta query -- se pagaba
        siempre, en cada llamada. Nodos/aristas de un grafo NO cambian
        durante una corrida (un backtest hace miles de llamadas a
        `execute()` sobre el MISMO grafo) -- un caller como `paper_runner.py`
        puede construir ambos UNA vez, antes de su loop de velas, y pasarlos
        en cada tick. Ver el plan de perf.

        `candle_cache` (opcional) -- mismo criterio que `nodes`/`edges`, pero
        para los DATOS: la historia de velas que los nodos `get-candles` van a
        pedir, ya cargada en memoria y llaveada por `(symbol, timeframe)`. En
        un backtest esa historia es estática, así que volver a pedirla a la BD
        en cada vela es puro desperdicio (2 consultas remotas y 1.000 filas
        por vela en un grafo de complejidad media). Sin este parámetro el
        comportamiento es el de siempre -- ir a la BD -- que es lo que siguen
        haciendo el camino en vivo y el "Execute" del builder. Ver
        `ExecutionState.candle_cache` y `docs/plans/backtest_perf_plan.md`.

        `account_context_cache` (opcional) -- mismo criterio, para la
        resolución de "qué cuenta/broker le toca a este nodo"
        (`nodes/execution.py::_account_context`), llaveada por `node.pk`. Ver
        `ExecutionState.account_context_cache`.
        """
        state = ExecutionState(tick=tick, df=df, run=run, broker=broker,
                               allow_real_broker=allow_real_broker,
                               candle_cache=candle_cache,
                               account_context_cache=account_context_cache)
        # Hora de referencia de ESTA pasada -- la vela simulada/real si hay
        # una, si no el reloj real. Calculada UNA sola vez acá (no per-nodo):
        # todo nodo que corra en este mismo loop comparte el mismo
        # `pass_time`, así un consumidor (`MergeExecutor`) puede comparar
        # igualdad exacta para saber "esto es de ESTA pasada" -- ver
        # `ExecutionState.pass_time`.
        state.pass_time = state.tick.open_time if state.tick is not None else timezone.now()

        def _tick_time():
            return state.tick.open_time if state.tick is not None else None

        # ---- Build node lookups across the entire graph ----
        all_db_nodes = nodes if nodes is not None else list(self.graph.nodes.select_related("type").all())
        # `source_node__type`/`target_node__type` acá (no solo en los ~13
        # call sites que antes hacían su propia query con su propio
        # select_related distinto) -- es la ÚNICA query real de aristas de
        # toda la pasada ahora, así que tiene que traer de antemano todo lo
        # que CUALQUIER consumidor (`nodes/_shared.py::incoming_edges`/
        # `outgoing_edges`, y los ~13 call sites que ahora los usan) vaya a
        # necesitar sin querying de nuevo. Ver el plan de perf.
        all_db_edges = (
            edges if edges is not None
            else list(self.graph.edges.select_related("source_node__type", "target_node__type").all())
        )
        nodes_by_client_id = {n.client_id: n for n in all_db_nodes}
        all_nodes_by_pk = {n.pk: n for n in all_db_nodes}

        # ---- Pre-load cached outputs into state (all modes) ----
        cached, cached_produced_at = _cached_outputs_for_read(run)
        for client_id, output in cached.items():
            node = nodes_by_client_id.get(client_id)
            if node is not None:
                result = NodeExecutionResult(output=output)
                produced_at_str = cached_produced_at.get(client_id)
                if produced_at_str:
                    result.produced_at = datetime.fromisoformat(produced_at_str)
                state.node_outputs[node.pk] = result
                state.executed_nodes[node.pk] = node

        # ---- Build ordered node list ----
        if mode == "single":
            if target_node_pk is None:
                raise ValueError("target_node_pk required for mode='single'")
            ordered_nodes = [n for n in all_db_nodes if n.pk == target_node_pk]
            if not ordered_nodes:
                raise ValueError(f"Target node pk={target_node_pk} not found in graph")
            db_nodes = all_db_nodes
            db_edges = all_db_edges
        else:
            if mode == "cascade" and target_node_pk is not None:
                # "Execute Cascade" real: el nodo clickeado y todo lo que
                # sigue hacia adelante -- nunca sus ancestros/hermanos (a
                # diferencia de "up_to", que sí parte de la raíz).
                reachable_pks = reachable_from(target_node_pk, all_db_edges)
            else:
                reachable_pks = reachable_from(trigger_node.pk, all_db_edges)
            db_nodes = [n for n in all_db_nodes if n.pk in reachable_pks]
            db_edges = [e for e in all_db_edges if e.source_node_id in reachable_pks and e.target_node_id in reachable_pks]
            ordered_nodes = self._topological_order(db_nodes, db_edges)

            if mode == "up_to" and stop_at_pk is not None:
                for idx, n in enumerate(ordered_nodes):
                    if n.pk == stop_at_pk:
                        ordered_nodes = ordered_nodes[: idx + 1]
                        break

        nodes_by_pk = {n.pk: n for n in db_nodes}

        # `all_db_edges` (TODO el grafo), no `db_edges` (el sub-grafo
        # alcanzable de ESTA pasada) -- `node.incoming_edges.all()`/
        # `node.outgoing_edges.all()` (lo que esto reemplaza) SIEMPRE
        # devolvía TODAS las aristas de un nodo, sin importar si su origen
        # es alcanzable desde el trigger de esta pasada. `FlowJoinExecutor`/
        # `MergeExecutor` dependen exactamente de esto -- sincronizan ramas
        # de triggers DISTINTOS, cuyo origen nunca está en `db_edges` de la
        # pasada de ninguno de los dos por separado. Usar `db_edges` acá
        # rompía esa sincronización silenciosamente (bug real, atrapado por
        # `test_flow_control.py` corriendo esta misma suite). El resto de
        # los usos de abajo (`nodes_by_pk`/`state.executed_nodes` filtrando
        # por lo que de verdad corrió) ya descartan correctamente cualquier
        # arista "extra" cuyo origen no sea parte de esta pasada -- ver el
        # plan de perf.
        outgoing_by_source = defaultdict(list)
        incoming_by_target = defaultdict(list)
        for edge in all_db_edges:
            outgoing_by_source[edge.source_node_id].append(edge)
            incoming_by_target[edge.target_node_id].append(edge)
        # Expuesto en `state` para que `nodes/_shared.py::incoming_edges`/
        # `outgoing_edges` (y todo lo que ya no consulta la BD por su cuenta,
        # ver el plan de perf) lo consulten en memoria en vez de disparar su
        # propia query por nodo.
        state.edges_by_target = incoming_by_target
        state.edges_by_source = outgoing_by_source

        # Se acumulan acá y se escriben con UN `bulk_create` al final del
        # loop (ver el plan de perf) en vez de un `.create()` por nodo --
        # nada lee estas filas hasta que `execute()` retorna del todo
        # (el único lugar que las consulta es el caller, después de este
        # método), así que no hace falta que cada una quede persistida al
        # instante.
        pending_logs: list[NodeExecutionLog] = []

        # Solo relevante para una pasada AISLADA (un nodo suelto, o una
        # cascada que arranca en un nodo cualquiera, no en la raíz real) --
        # en una pasada real de producción (dispatch_candle/backtest/manual-
        # run, `target_node_pk is None`) es NORMAL que una rama de OTRO
        # trigger real todavía no tenga output en este ciclo; activar esto
        # ahí saltearía nodos legítimos. Ver el plan de perf.
        missing_input_check_active = mode == "single" or (mode == "cascade" and target_node_pk is not None)

        for node in ordered_nodes:
            # Branch pruning: nodos conectados a un gate booleano (cualquier
            # nodo cuyo NodeDefinition.outputs declare puertos "true"/"false"
            # -- IF/IF-ELSE, o cualquier nodo de riesgo tipo Max Filled
            # Operations) via un puerto que no coincide con el resultado del
            # gate se saltan. Si TODOS los incoming edges de un nodo vienen de
            # gates con puerto bloqueado, el nodo no corre (ni sus
            # descendientes, salvo que tengan otra ruta abierta).  Se pasan
            # db_edges (solo aristas del sub-grafo actual) en vez de
            # node.incoming_edges.all() (TODO el grafo) para no confundir
            # aristas de fuera de la sub-red alcanzable.
            if mode != "single" and self._should_skip_node(node, state, db_edges, all_nodes_by_pk):
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message="Pruned by IF branch (no open path)", tick_time=_tick_time(),
                ))
                continue

            # Bypass real de "Disable node" (antes solo un estado visual del
            # cliente, nunca respetado acá) -- mismo camino de log que "no
            # hay executor registrado", el nodo simplemente no corre.
            if node.disabled:
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message="Node is disabled in graph", tick_time=_tick_time(),
                ))
                continue

            # "Execute"/"Execute Cascade" sobre un nodo aislado: si TODOS sus
            # padres (`all_db_edges`, no `db_edges` -- incluye aristas desde
            # nodos fuera de esta pasada) nunca corrieron (ni están en el
            # caché precargado ni se ejecutaron recién en este mismo loop --
            # ambos casos ya viven en `state.executed_nodes`), el nodo se
            # saltea con un log claro en vez de correr con un input que
            # nadie le dio. "TODOS ausentes" (no "alguno") para no romper
            # nodos con entradas opcionales tipo OR-gate.
            #
            # Excepción: el propio nodo clickeado de un "Execute Cascade"
            # (`node.pk == target_node_pk`) NUNCA se chequea acá -- es la
            # RAÍZ de esta pasada por definición ("run this cell and below"),
            # igual que "Execute" sobre ese mismo nodo en modo `single` ya lo
            # trataría (correrlo con lo que tenga, no exigirle su ancestro
            # externo). Sin esta excepción, cualquier "Execute Cascade" desde
            # un nodo intermedio con un padre real fuera del cascade se
            # saltearía a sí mismo de entrada -- y como solo se agrega a
            # `state.executed_nodes` tras una ejecución EXITOSA, ese self-skip
            # arrastra en cadena a TODOS sus descendientes también (bug real,
            # atrapado corriendo esta misma suite por primera vez).
            if missing_input_check_active and not (mode == "cascade" and node.pk == target_node_pk):
                # Sub-node slots (Broker/Chart, `is_subnode_slot` en el
                # catálogo) quedan afuera de este chequeo -- el sub-node
                # conectado (ej. Binance/PaperBroker) nunca corre por su
                # propio executor (`is_executable=False`, es config, no un
                # padre que produce datos), así que jamás podría aparecer en
                # `state.executed_nodes` -- sin esta exclusión, CUALQUIER
                # nodo con un sub-node requerido (ej. On Candle) quedaba
                # permanentemente bloqueado en modo `single`, sin importar
                # cuántas veces se haya corrido antes el grafo (bug real,
                # atrapado seedeando una estrategia nueva desde cero por
                # primera vez -- toda estrategia ya usada en este entorno
                # tenía nodos on-candle con sub-nodes ya "tibios" por otros
                # caminos, enmascarando esto).
                subnode_slot_ports = {
                    inp.get("id") for inp in (node.type.inputs or []) if inp.get("is_subnode_slot")
                }
                incoming = [
                    e for e in all_db_edges
                    if e.target_node_id == node.pk and e.target_port not in subnode_slot_ports
                ]
                if incoming and not any(e.source_node_id in state.executed_nodes for e in incoming):
                    labels = [
                        source.label or source.type.label
                        for source in (all_nodes_by_pk.get(e.source_node_id) for e in incoming)
                        if source is not None
                    ]
                    pending_logs.append(NodeExecutionLog(
                        run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                        error_message=(
                            f"Waiting on upstream node(s) that haven't run yet: {', '.join(labels)}. "
                            "Run Execute Cascade first."
                        ),
                        tick_time=_tick_time(),
                    ))
                    continue

            executor = get_executor(node.type_id)
            if executor is None:
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message=f"No executor registered for '{node.type_id}'", tick_time=_tick_time(),
                ))
                continue

            try:
                # Resolución de mercado "just-in-time", nunca premeditada:
                # se invoca acá, no antes de arrancar el loop, para CUALQUIER
                # nodo trigger que todavía no tenga vela propia -- sea la
                # raíz de un "up_to", el nodo clickeado en "single"/"cascade",
                # o cualquier otro trigger más abajo en el camino. Los
                # callers que ya traen `state.tick` desde el inicio
                # (dispatch.py/paper_runner.py/manual_run.py, nunca pasan
                # `resolve_trigger_data`) nunca entran acá.
                if state.tick is None and node.type.category_id == "events" and resolve_trigger_data is not None:
                    state.tick, state.df = resolve_trigger_data(node)
                # `execute_backtest()` en vez de `execute()` durante un
                # backtest -- por defecto son el mismo método
                # (`NodeExecutor.execute_backtest` delega a `execute()`), así
                # que esto no cambia nada para los executors que no lo
                # sobreescriben. Ver `base.py::NodeExecutor.execute_backtest`.
                run_backtest = run.run_mode == WorkflowRunMode.BACKTEST
                method = executor.execute_backtest if run_backtest else executor.execute
                result = method(node, state)
            except WorkflowHalt as halt:
                # `str(halt)`, no un texto hardcodeado -- el mensaje real lo
                # decide quien lanza (`StopWorkflowExecutor`, hoy el único
                # que usa `WorkflowHalt`), incluyendo su param opcional
                # `reason` -- antes este `except` descartaba ese mensaje y
                # siempre mostraba el mismo texto genérico, sin importar la
                # causa real del corte.
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.SKIPPED,
                    error_message=str(halt), tick_time=_tick_time(),
                ))
                break
            except Exception as exc:
                # `on_error="stop"` (nuevo default, antes el motor SIEMPRE
                # seguía en silencio) corta el resto de `ordered_nodes` para
                # esta pasada -- para un motor que coloca órdenes reales,
                # seguir tras el fallo de un nodo de riesgo/entrada es
                # peligroso. El aviso de "detenido" viaja en el mismo
                # error_message (curate_and_append_logs ya narra las filas
                # FAILED como entradas nivel "error" en el tab Logs, no hace
                # falta un mecanismo nuevo).
                halted = node.on_error != NodeErrorPolicy.CONTINUE
                message = str(exc)
                if halted:
                    message = f"{message} — execution halted, remaining nodes in this pass were not run."
                pending_logs.append(NodeExecutionLog(
                    run=run, node=node, status=NodeExecutionLogStatus.FAILED, error_message=message, tick_time=_tick_time()
                ))
                if halted:
                    break
                continue

            # Sellado acá, no por el executor -- todo nodo que corra en este
            # mismo loop comparte el mismo `state.pass_time` (ver arriba),
            # sin tocar los 40+ executors existentes ni forzar una forma de
            # `output` particular (varios devuelven listas/escalares, no
            # solo dicts).
            result.produced_at = state.pass_time
            state.node_outputs[node.pk] = result
            state.executed_nodes[node.pk] = node
            pending_logs.append(NodeExecutionLog(
                run=run, node=node, status=NodeExecutionLogStatus.SUCCESS,
                output=self._log_output(result.output, run), tick_time=_tick_time(),
            ))

            if result.context_key:
                for edge in outgoing_by_source.get(node.pk, []):
                    target = nodes_by_pk.get(edge.target_node_id)
                    if target is not None and target.type_id == "context":
                        # Namespaced under "detectors" so it can't collide
                        # with user variables (see nodes/variables.py) or
                        # engine-internal bookkeeping (see context_ns.py) --
                        # all three used to share one flat top-level dict.
                        detectors = run.context_data.setdefault("detectors", {})
                        bucket = detectors.setdefault(result.context_key, [])
                        if isinstance(result.output, list):
                            bucket.extend(result.output)
                        else:
                            bucket.append(result.output)

        if pending_logs:
            NodeExecutionLog.objects.bulk_create(pending_logs)

        # ---- Save outputs to cache (by client_id, stable across syncs) ----
        cached, cached_produced_at = _cached_outputs_for_write(run)
        for pk, result in state.node_outputs.items():
            node = nodes_by_pk.get(pk)
            if node is not None:
                cached[node.client_id] = result.output
                if result.produced_at is not None:
                    cached_produced_at[node.client_id] = result.produced_at.isoformat()

        run.save(update_fields=["context_data"])
        return state

    def finish_run(self, run: WorkflowRun) -> None:
        run.status = WorkflowRunStatus.SUCCESS
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at"])

    @staticmethod
    def _log_output(output, run):
        """Lo que se guarda como `NodeExecutionLog.output`.

        Igual que siempre fuera de BACKTEST. En backtest se recorta (ver
        `log_utils.shrink_output_for_log`): ahí el mismo nodo escribe una fila
        por vela, y guardar entero el output de un `get-candles` significaba
        85 MB por corrida para alimentar renglones de 240 caracteres que
        `_compact` truncaba igual -- hasta que la consulta final de
        `curate_and_append_logs` se topó con el `statement timeout` de
        Supabase y tumbó un backtest ya terminado."""
        from workflows.execution.log_utils import shrink_output_for_log

        safe = WorkflowEngine._safe_output(output)
        if getattr(run, "run_mode", None) != WorkflowRunMode.BACKTEST:
            return safe
        return shrink_output_for_log(safe)

    @staticmethod
    def _safe_output(output):
        # Los NodeExecutor devuelven estructuras ya JSON-seguras (dict/list/
        # escalares) — no se intenta serializar objetos Python arbitrarios.
        return output if isinstance(output, (dict, list, str, int, float, bool, type(None))) else str(output)

    @staticmethod
    def _topological_order(db_nodes, db_edges):
        """Kahn's algorithm -- mismo criterio que topologicalOrder() del
        frontend (lib/builder-graph-ops.ts), aplicado sobre WorkflowNode.pk."""
        in_degree = {node.pk: 0 for node in db_nodes}
        adjacency = defaultdict(list)
        for edge in db_edges:
            if edge.source_node_id in in_degree and edge.target_node_id in in_degree:
                adjacency[edge.source_node_id].append(edge.target_node_id)
                in_degree[edge.target_node_id] += 1

        nodes_by_pk = {node.pk: node for node in db_nodes}
        queue = deque(pk for pk, degree in in_degree.items() if degree == 0)
        order = []

        while queue:
            pk = queue.popleft()
            order.append(nodes_by_pk[pk])
            for neighbor in adjacency[pk]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        return order

    @staticmethod
    def _should_skip_node(
        node, state: ExecutionState, db_edges: list | None = None, nodes_by_pk: dict | None = None
    ) -> bool:
        """Branch pruning para gates booleanos: un nodo se salta si TODOS sus
        incoming edges vienen de gates (cualquier nodo cuyo NodeDefinition.
        outputs declare AMBOS puertos "true"/"false" -- hoy IF/IF-ELSE y Max
        Filled Operations, y cualquier futuro nodo de dos puertos sin tocar
        este archivo) cuyo source_port no coincide con el resultado del gate
        (True -> puerto "true", False -> puerto "false").

        Si un nodo tiene al menos UN incoming edge de:
        - un nodo que NO es un gate booleano de dos puertos, o
        - un gate cuyo puerto coincide con su resultado,
        el nodo SÍ se ejecuta (path abierto).

        Trigger nodes (sin incoming edges) siempre corren.

        `nodes_by_pk` (pk -> WorkflowNode, TODO el grafo, no solo el
        sub-grafo alcanzable) resuelve "¿el origen de este edge ES un gate
        booleano?" de forma ESTÁTICA -- el tipo de un nodo no depende de si
        ya corrió. Deliberadamente separado de `state.node_outputs`/
        `state.executed_nodes` (que solo importan para "¿YA corrió, y con
        qué resultado?"): antes ambas preguntas se resolvían con
        `state.executed_nodes`, lo que confundía "es un gate que aún no
        corrió" (conservador: podría estar cerrado, hay que esperar) con "es
        un nodo CUALQUIERA -- no gate -- que aún no corrió por una razón
        ajena a esta pasada" (ej. una rama de OTRO trigger, o un hermano
        deshabilitado) -- ese segundo caso SIEMPRE debe ser un path abierto,
        sin importar si corrió o no (bug real, atrapado corriendo esta suite
        por primera vez -- ver el plan). Si no se pasa (compatibilidad con
        los tests unitarios de `test_engine.py`, que no modelan un grafo
        completo), cae al comportamiento anterior.

        `db_edges` es la lista de aristas del sub-grafo actual (alcanzable
        desde el trigger) -- si se pasa (siempre, desde `execute()`), se
        filtra en memoria en vez de disparar una query propia por nodo
        (`node.incoming_edges.all()`, un N+1 real sobre la cascada completa
        -- ver el plan de perf). Solo se cae a la query cuando se llama sin
        `db_edges` (ningún caller real hoy).
        """
        if db_edges is not None:
            edges = [e for e in db_edges if e.target_node_id == node.pk]
            if not edges:
                return False
        else:
            all_edges = list(node.incoming_edges.all())
            if not all_edges:
                return False
            edges = all_edges

        # Solo las aristas que llegan a la COMPUERTA deciden si hay camino
        # abierto. Un cable a un puerto de datos (`structure`, `reference`) no
        # rescata a un nodo de una rama cerrada: antes bastaba uno para que el
        # nodo dejara de ser podable, y como los puertos de datos vienen de
        # nodos normales (no gates), el bucle de abajo devolvía "path abierto"
        # en el primer cable. El caso real: un `limit-order` con la vela
        # cableada a `structure` seguía corriendo con el IF en False -- y el
        # log decía que había corrido, no que la rama estaba cerrada.
        #
        # Sin puertos declarables (`None`), se mira todo, como antes.
        gate_ports = gate_port_ids(node)
        if gate_ports is not None:
            solo_compuerta = [e for e in edges if e.target_port in gate_ports]
            # Si TODO lo que entra son datos, no hay compuerta que juzgar y no
            # se poda: la decisión de disparar o no es del executor.
            if solo_compuerta:
                edges = solo_compuerta

        for edge in edges:
            source_node = (nodes_by_pk or {}).get(edge.source_node_id) or state.executed_nodes.get(edge.source_node_id)
            if source_node is None:
                # Ni en el grafo ni ejecutado -- genuinamente desconocido, no
                # podemos saber su puerto → no bloquea, pero tampoco rescata.
                continue
            source_ports = {p["id"] for p in source_node.type.outputs}
            is_boolean_gate = "true" in source_ports and "false" in source_ports
            if not is_boolean_gate:
                # Incoming de nodo no-gate = path abierto siempre, SIN
                # IMPORTAR si ya corrió -- su tipo (no su estado de
                # ejecución) es lo que dice que nunca bloquea.
                return False
            source_output = state.node_outputs.get(edge.source_node_id)
            if source_output is None:
                continue
            output = source_output.output
            gate_result = output.get("result") if isinstance(output, dict) else None
            if gate_result is None:
                return False
            # Si el puerto coincide con el resultado, hay path abierto
            if (gate_result and edge.source_port == "true") or (not gate_result and edge.source_port == "false"):
                return False

        # No encontramos ningún path abierto → skip (pruning conservador)
        return True
