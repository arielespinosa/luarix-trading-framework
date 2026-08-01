"""`compile_strategy` — preparación de una estrategia antes de correrla
(draft/backtest/deploy): valida el grafo (Fase 1) y, solo si eso pasa,
verifica/completa la cobertura de velas que sus nodos `on-candle`/
`get-candles` necesitan (Fase 2). Un solo punto de entrada para los 3
caminos de lanzamiento (`workflows/viewsets/node_execution.py`,
`backtesting/execution/paper_runner.py`, `workflows/execution/lifecycle.py`)
que hoy resuelven esto cada uno a su manera, ninguno completo (ver el plan).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from django.db.models import Count, Max, Min

from marketdata.coverage import candles_duration, ensure_full_coverage, has_complete_coverage
from workflows.execution.graph_utils import reachable_from, trigger_nodes
from workflows.execution.live_manager import resolve_broker_account_for_on_candle
from workflows.execution.validation import (
    node_executor_validation_errors,
    required_param_problems,
    unresolvable_get_candles_timeframe_errors,
    validate_for_deploy,
)
from workflows.execution.warmup import warmup_candles
from workflows.models import WorkflowRunMode

if TYPE_CHECKING:
    from brokers.models import BrokerAccount
    from workflows.models import WorkflowGraph

logger = logging.getLogger(__name__)

# (step_key, status: "running"|"ok"|"error", message)
ProgressCallback = Callable[[str, str, "str | None"], None]


@dataclass
class CompileStep:
    key: str
    label: str


@dataclass
class CompileResult:
    errors: list[str] = field(default_factory=list)
    # Problemas que NO bloquean. Hoy solo uno: cobertura de velas incompleta
    # en un DEPLOY (ver `_coverage_is_blocking`). Un backtest sigue fallando
    # por lo mismo -- ahí las velas que faltan son el objeto del ejercicio.
    warnings: list[str] = field(default_factory=list)
    # Los needs ya enumerados (con su `warmup_candles` resuelto) -- para que
    # un caller (ej. `PaperBacktestRunner.run()`) pueda leer de vuelta
    # EXACTAMENTE cuánto warm-up ya quedó garantizado/cubierto acá, en vez
    # de tener que volver a llamar `enumerate_candle_needs` por su cuenta y
    # arriesgarse a que diverja. Poblado incluso en un compile fallido (se
    # calcula ANTES de la Fase 1, para el plan de pasos inicial).
    needs: list["CandleNeed"] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class CandleNeed:
    provider: str | None
    symbol: str
    timeframe: str
    broker_account: "BrokerAccount | None"
    # Cuántas velas de warm-up piden, como máximo, los nodos que leen ESTA
    # combinación (provider, symbol, timeframe) directamente (ver
    # `workflows/execution/warmup.py` + `_max_warmup_for_anchors` abajo) --
    # 0 (default) para needs armados a mano en tests que no ejercitan esto,
    # o cuando ningún consumidor tiene un calculador registrado.
    warmup_candles: int = 0


def _report(on_progress: ProgressCallback | None, step_key: str, status: str, message: str | None = None) -> None:
    if on_progress:
        on_progress(step_key, status, message)


def _get_candles_account(graph: "WorkflowGraph", mode: str, override: "BrokerAccount | None"):
    """Qué cuenta usan los nodos `get-candles` del grafo para resolver su
    proveedor -- en BACKTEST es la cuenta de datos del propio `BacktestRun`
    (pasada explícita por el caller, ver `override`, porque no hay forma de
    llegar a un `BacktestRun` desde `graph` solo); en draft/deploy es
    `graph.data_broker_account` (mismo campo que `GetCandlesExecutor` usa
    hoy en tiempo de ejecución vía `resolve_data_provider`) si ya está
    seteado -- pero ese campo solo se llena al hacer deploy (ver
    `WorkflowGraphLifecycleView`), así que en un grafo todavía en draft
    (nunca desplegado) siempre da `None`, aunque su `on-candle` YA tenga un
    sub-nodo Broker real conectado. Sin este fallback, `enumerate_candle_needs`
    nunca resuelve cuenta para los `get-candles` de un grafo en draft, y
    "Load Candles"/`WorkflowChartCandlesView` no tiene de dónde traer velas
    para inicializar el chart -- justo el caso que ese endpoint existe para
    cubrir. No cambia `resolve_data_provider` (tiempo de ejecución real de
    `GetCandlesExecutor`, que sigue sin filtrar por proveedor si
    `graph.data_broker_account` es `None` -- comportamiento ya probado en
    vivo, fuera de alcance)."""
    if mode == WorkflowRunMode.BACKTEST:
        return override
    if graph.data_broker_account is not None:
        return graph.data_broker_account
    for trigger in graph.nodes.filter(type_id="on-candle").select_related("type"):
        account = resolve_broker_account_for_on_candle(trigger, graph)
        if account is not None:
            return account
    return None


def _provider_for_get_candles_node(node, get_candles_account: "BrokerAccount | None"):
    """Prioridad EXACTA de `GetCandlesExecutor.execute()`: el override
    `config.broker` del nodo gana siempre sobre la cuenta de datos del
    grafo/backtest -- pero ese override es solo la ETIQUETA de qué
    partición leer (mismo criterio que `resolve_data_provider`/
    `marketdata/services.py`: nunca implica credenciales para traer velas
    NUEVAS de un broker distinto -- eso solo lo puede hacer la cuenta
    conectada de verdad). Si el override no coincide con esa cuenta, no hay
    ninguna forma válida de auto-completar esa partición: se devuelve
    `broker_account=None` a propósito, que ya hace que el chequeo de
    cobertura de `compile_strategy` lo reporte como "falta un broker real
    conectado" en vez de arriesgarse a usar credenciales equivocadas."""
    override = node.config.get("broker")
    if not override:
        provider = (
            get_candles_account.broker_id.lower()
            if get_candles_account and get_candles_account.broker_id != "PAPER"
            else None
        )
        return provider, get_candles_account
    provider = override.lower()
    if get_candles_account is not None and get_candles_account.broker_id.lower() == provider:
        return provider, get_candles_account
    return provider, None


def _max_warmup_for_anchors(anchor_nodes: list, edges_by_source: dict, edges_by_target: dict) -> int:
    """El máximo warm-up que pide, entre TODOS los nodos consumidores
    directos (puerto "in", un solo salto -- ver
    `nodes/_shared.py::_resolve_upstream_candles`: un nodo SMC/indicador
    SOLO lee del `get-candles`/`on-candle` conectado a su propia entrada,
    nunca de una cadena más larga) de cualquiera de `anchor_nodes` (todos
    los `on-candle`/`get-candles` que producen la MISMA `(provider, symbol,
    timeframe)`)."""
    best = 0
    for anchor in anchor_nodes:
        for edge in edges_by_source.get(anchor.pk, []):
            if edge.target_port != "in":
                continue
            best = max(best, warmup_candles(edge.target_node, edges_by_target))
    return best


def enumerate_candle_needs(
    graph: "WorkflowGraph", mode: str, get_candles_broker_account: "BrokerAccount | None",
    symbol: str | None = None,
) -> list[CandleNeed]:
    """Enumera, sin ejecutar nada, cada `(provider, symbol, timeframe)`
    único que el grafo necesita -- mismo patrón que
    `live_manager.py::LiveFeedManager._compute_needed_subscriptions` (ya
    existe, hace esto mismo para todos los grafos LIVE), acotado a UN
    grafo y también cubriendo `get-candles` (que esa función no mira).

    `symbol` ahora forma parte de la clave (antes solo `(provider,
    timeframe)`, invisible a un `get-candles` con símbolo distinto al de la
    estrategia -- ver el plan de perf) y cada need lleva además su
    `warmup_candles` (ver `_max_warmup_for_anchors`/`warmup.py`)."""
    # `symbol` (opcional) -- el par que va a operar la corrida, cuando NO es el
    # de la estrategia. Lo pasa `PaperBacktestRunner` para poder probar la
    # misma lógica sobre otro activo: sin esto se garantizaría la cobertura de
    # velas del par de la estrategia y el backtest correría a ciegas sobre el
    # que de verdad pidió el usuario. Ver `nodes/_shared.py::run_symbol`.
    strategy_symbol = symbol or graph.strategy.symbol_id
    needs: dict[tuple, CandleNeed] = {}
    anchors_by_key: dict[tuple, list] = defaultdict(list)

    def add_need(provider, symbol, timeframe, account, anchor_node) -> None:
        if not timeframe:
            return
        key = (provider, symbol, timeframe)
        if key not in needs:
            needs[key] = CandleNeed(provider=provider, symbol=symbol, timeframe=timeframe, broker_account=account)
        anchors_by_key[key].append(anchor_node)

    nodes = list(graph.nodes.select_related("type").all())
    edges = list(graph.edges.select_related("source_node__type", "target_node__type").all())
    edges_by_target: dict[int, list] = defaultdict(list)
    edges_by_source: dict[int, list] = defaultdict(list)
    for edge in edges:
        edges_by_target[edge.target_node_id].append(edge)
        edges_by_source[edge.source_node_id].append(edge)

    on_candle_nodes = [n for n in nodes if n.type_id == "on-candle"]
    for node in on_candle_nodes:
        account = resolve_broker_account_for_on_candle(node, graph)
        provider = account.broker_id.lower() if account and account.broker_id != "PAPER" else None
        add_need(provider, strategy_symbol, node.config.get("timeframe"), account, node)

    get_candles_nodes = [n for n in nodes if n.type_id == "get-candles"]
    if get_candles_nodes:
        get_candles_account = _get_candles_account(graph, mode, get_candles_broker_account)
        # "Blank" timeframe en get-candles == "el del trigger que la
        # alcance" (mismo fallback que `GetCandlesExecutor` hace en tiempo
        # de ejecución vía `tick.timeframe`) -- se resuelve estáticamente
        # por alcanzabilidad, solo contra triggers `on-candle` (el único
        # tipo de trigger con `timeframe` propio -- ver
        # `unresolvable_get_candles_timeframe_errors`, que bloquea en Fase 1
        # el caso donde esto no alcanza a resolver nada).
        if on_candle_nodes and any(not n.config.get("timeframe") for n in get_candles_nodes):
            reachable_by_trigger = {t.pk: reachable_from(t.pk, edges) for t in on_candle_nodes}
        else:
            reachable_by_trigger = {}

        for node in get_candles_nodes:
            node_provider, node_account = _provider_for_get_candles_node(node, get_candles_account)
            node_symbol = node.config.get("symbol") or strategy_symbol
            explicit_timeframe = node.config.get("timeframe")
            if explicit_timeframe:
                add_need(node_provider, node_symbol, explicit_timeframe, node_account, node)
                continue
            for trigger in on_candle_nodes:
                if node.pk in reachable_by_trigger.get(trigger.pk, ()):
                    add_need(node_provider, node_symbol, trigger.config.get("timeframe"), node_account, node)

    for key, need in needs.items():
        need.warmup_candles = _max_warmup_for_anchors(anchors_by_key[key], edges_by_source, edges_by_target)

    return list(needs.values())


def _candle_step_key(need: CandleNeed) -> str:
    return f"candles:{need.provider or 'any'}:{need.symbol}:{need.timeframe}"


def _candle_step_label(need: CandleNeed) -> str:
    provider_suffix = f" ({need.provider})" if need.provider else ""
    return f"Verificando velas {need.symbol} {need.timeframe}{provider_suffix}"


def _coverage_error(need: CandleNeed, start: datetime, end: datetime) -> str:
    """El mensaje de "faltan velas", con NÚMEROS.

    El texto anterior era "El broker no devolvió todas las velas esperadas de
    BTCUSDT 1h para el rango solicitado" y no permitía distinguir tres cosas
    muy distintas: que el broker no tenga histórico tan atrás, que devuelva
    solo una ventana reciente (el caso real de Bitunix, cuyo endpoint de kline
    no acotaba por tiempo), o que falten unas pocas velas sueltas por un hueco
    del proveedor. Con "1.2 de 4.383 velas, cubiertas del X al Y" se ve de un
    golpe cuál de las tres es."""
    base = f"Faltan velas de {need.symbol} {need.timeframe} para el rango solicitado"
    consejo = (
        " Prueba un rango más corto y reciente, o un timeframe mayor; si el proveedor no tiene "
        "ese histórico, cambia la cuenta de datos. En un despliegue en vivo esto es solo un "
        "aviso: los indicadores arrancan con menos historia de la ideal y se calientan con las "
        "velas nuevas."
    )
    try:
        from marketdata.coverage import expected_candle_count
        from marketdata.models import Candle
        from marketdata.partition_utils import partition_key

        esperadas = expected_candle_count(need.timeframe, start, end)
        filtros: dict = {"interval_code": need.timeframe, "time__range": (start, end)}
        if need.provider:
            filtros["provider_symbol"] = partition_key(need.provider, need.symbol)
        else:
            filtros["symbol"] = need.symbol
        rango = Candle.objects.filter(**filtros).aggregate(
            n=Count("time"), desde=Min("time"), hasta=Max("time"),
        )
        detalle = f"hay {rango['n']} de {esperadas} esperadas"
        if rango["n"]:
            detalle += f", cubriendo de {rango['desde']:%Y-%m-%d %H:%M} a {rango['hasta']:%Y-%m-%d %H:%M} UTC"
        return f"{base}: {detalle}.{consejo}"
    except Exception:
        # El detalle es un DIAGNÓSTICO. Que falle calcularlo (fechas en un
        # formato inesperado, la partición del símbolo sin crear todavía) no
        # puede tapar el error real que se está reportando, que es "faltan
        # velas".
        logger.exception("No se pudo calcular el detalle de cobertura de %s %s", need.symbol, need.timeframe)
        return f"{base}.{consejo}"


def compile_strategy(
    graph: "WorkflowGraph",
    mode: str,
    *,
    start: datetime,
    end: datetime,
    get_candles_broker_account: "BrokerAccount | None" = None,
    on_progress: ProgressCallback | None = None,
    symbol: str | None = None,
) -> CompileResult:
    """Prepara `graph` para correr en `mode` (`WorkflowRunMode.MANUAL`
    /`ON_CANDLE`/`BACKTEST`) -- Fase 1 valida (estructura + params
    requeridos + `NodeExecutor.validate()` de cada nodo), Fase 2 (solo si la
    1 no tuvo errores) verifica/completa velas para cada `on-candle`/
    `get-candles` del grafo en `[start, end]`. `get_candles_broker_account`
    solo hace falta en modo `BACKTEST` (la cuenta de datos del
    `BacktestRun` -- draft/deploy usan `graph.data_broker_account`).
    `on_progress`, si se pasa, se llama en cada paso -- ver
    `workflows/consumer.py`/`backtesting/consumer.py` para cómo esto llega
    al frontend en tiempo real."""
    needs = enumerate_candle_needs(graph, mode, get_candles_broker_account, symbol=symbol)

    steps = [
        CompileStep("validate_structure", "Validando estructura del workflow"),
        CompileStep("validate_nodes", "Validando nodos"),
    ] + [CompileStep(_candle_step_key(n), _candle_step_label(n)) for n in needs]
    if on_progress:
        on_progress("__plan__", "plan", [{"key": s.key, "label": s.label} for s in steps])

    errors: list[str] = []
    warnings: list[str] = []
    # Un DEPLOY es el ÚNICO modo donde la ventana de velas es puro
    # CALENTAMIENTO: sirve para que EMA/RSI/estocástico tengan historia y no
    # devuelvan basura en el primer tick en vivo, pero la corrida opera sobre
    # velas FUTURAS. Que falten velas de hace 8 horas no invalida nada -- el
    # motor va acumulando con cada vela nueva. Así que ahí se avisa, no se
    # bloquea.
    #
    # Backtest y "Execute" manual operan sobre la ventana HISTÓRICA misma: si
    # faltan velas, el resultado parece válido y no lo es. Ahí sigue siendo un
    # error bloqueante.
    #
    # Antes todos los modos se trataban igual, y el efecto era que no se podía
    # desplegar en 1m contra un broker que solo sirve ~200 velas por consulta:
    # el deploy se rechazaba exigiendo 501 velas de calentamiento que ese
    # proveedor no da (caso real, LTCUSDT 1m en Bitunix).
    coverage_blocks = mode != WorkflowRunMode.ON_CANDLE

    def _coverage_problem(step_key: str, message: str) -> None:
        if coverage_blocks:
            errors.append(message)
            _report(on_progress, step_key, "error", message)
        else:
            warnings.append(message)
            # "ok" y no "error": el paso no falló, el deploy sigue. El aviso
            # viaja en `warnings` y en el mensaje del paso.
            _report(on_progress, step_key, "ok", f"Aviso: {message}")

    _report(on_progress, "validate_structure", "running")
    structure_errors = validate_for_deploy(graph)
    if structure_errors:
        errors.extend(structure_errors)
        _report(on_progress, "validate_structure", "error", "; ".join(structure_errors))
        return CompileResult(errors=errors, needs=needs)
    _report(on_progress, "validate_structure", "ok")

    _report(on_progress, "validate_nodes", "running")
    node_errors = (
        required_param_problems(graph)
        + node_executor_validation_errors(graph)
        + unresolvable_get_candles_timeframe_errors(graph)
    )
    if node_errors:
        errors.extend(node_errors)
        _report(on_progress, "validate_nodes", "error", "; ".join(node_errors))
        return CompileResult(errors=errors, needs=needs)
    _report(on_progress, "validate_nodes", "ok")

    for need in needs:
        step_key = _candle_step_key(need)
        _report(on_progress, step_key, "running")
        # `warmup_start`, no `start`: cada need pide, además del rango real
        # pedido por el caller, la historia de calentamiento que sus propios
        # nodos consumidores necesitan (ver `enumerate_candle_needs` ->
        # `warmup.py`) -- para que EMA(200)/BB(50)/etc. calculen un valor
        # real desde la PRIMERA vela del rango, no uno truncado por falta de
        # historia previa. `need.warmup_candles == 0` (default, o ningún
        # consumidor con calculador registrado) deja `warmup_start is start`
        # sin tocar -- ningún caller (tests incluidos, que pasan `start`
        # como string) paga el costo de la resta cuando no hace falta.
        warmup_start = start
        if need.warmup_candles:
            warmup_start = start - candles_duration(need.timeframe, need.warmup_candles)

        if has_complete_coverage(need.provider, need.symbol, need.timeframe, warmup_start, end):
            _report(on_progress, step_key, "ok")
            continue

        if need.broker_account is None or need.broker_account.broker_id == "PAPER":
            _coverage_problem(
                step_key,
                f"Faltan velas de {need.symbol} {need.timeframe} y no hay un broker real "
                "conectado que pueda completarlas.",
            )
            continue

        ensure_full_coverage(need.broker_account, need.symbol, need.timeframe, warmup_start, end)
        if has_complete_coverage(need.provider, need.symbol, need.timeframe, warmup_start, end):
            _report(on_progress, step_key, "ok")
        else:
            _coverage_problem(step_key, _coverage_error(need, warmup_start, end))

    return CompileResult(errors=errors, warnings=warnings, needs=needs)
