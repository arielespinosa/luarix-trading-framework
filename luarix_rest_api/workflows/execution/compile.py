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
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from django.db.models import Count, Max, Min

from marketdata.coverage import ensure_full_coverage, has_complete_coverage
from workflows.execution.graph_utils import reachable_from, trigger_nodes
from workflows.execution.live_manager import resolve_broker_account_for_on_candle
from workflows.execution.validation import (
    node_executor_validation_errors,
    required_param_problems,
    validate_for_deploy,
)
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

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class CandleNeed:
    provider: str | None
    symbol: str
    timeframe: str
    broker_account: "BrokerAccount | None"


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


def enumerate_candle_needs(
    graph: "WorkflowGraph", mode: str, get_candles_broker_account: "BrokerAccount | None"
) -> list[CandleNeed]:
    """Enumera, sin ejecutar nada, cada `(provider, symbol, timeframe)`
    único que el grafo necesita -- mismo patrón que
    `live_manager.py::LiveFeedManager._compute_needed_subscriptions` (ya
    existe, hace esto mismo para todos los grafos LIVE), acotado a UN
    grafo y también cubriendo `get-candles` (que esa función no mira)."""
    symbol = graph.strategy.symbol_id
    needs: dict[tuple, CandleNeed] = {}

    def add_need(provider: str | None, timeframe: str | None, account: "BrokerAccount | None") -> None:
        if not timeframe:
            return
        key = (provider, timeframe)
        if key not in needs:
            needs[key] = CandleNeed(provider=provider, symbol=symbol, timeframe=timeframe, broker_account=account)

    for node in graph.nodes.filter(type_id="on-candle").select_related("type"):
        account = resolve_broker_account_for_on_candle(node, graph)
        provider = account.broker_id.lower() if account and account.broker_id != "PAPER" else None
        add_need(provider, node.config.get("timeframe"), account)

    get_candles_nodes = list(graph.nodes.filter(type_id="get-candles").select_related("type"))
    if get_candles_nodes:
        get_candles_account = _get_candles_account(graph, mode, get_candles_broker_account)
        get_candles_provider = (
            get_candles_account.broker_id.lower()
            if get_candles_account and get_candles_account.broker_id != "PAPER"
            else None
        )
        # "Blank" timeframe en get-candles == "el del trigger que la
        # alcance" (mismo fallback que `GetCandlesExecutor` hace en tiempo
        # de ejecución vía `tick.timeframe`) -- se resuelve estáticamente
        # por alcanzabilidad, igual criterio que `validate_for_deploy`.
        triggers = trigger_nodes(graph)
        if triggers and any(not n.config.get("timeframe") for n in get_candles_nodes):
            edges = list(graph.edges.all())
            reachable_by_trigger = {t.pk: reachable_from(t.pk, edges) for t in triggers}
        else:
            reachable_by_trigger = {}

        for node in get_candles_nodes:
            explicit_timeframe = node.config.get("timeframe")
            if explicit_timeframe:
                add_need(get_candles_provider, explicit_timeframe, get_candles_account)
                continue
            for trigger in triggers:
                if node.pk in reachable_by_trigger.get(trigger.pk, ()):
                    add_need(get_candles_provider, trigger.config.get("timeframe"), get_candles_account)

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
    needs = enumerate_candle_needs(graph, mode, get_candles_broker_account)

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
        return CompileResult(errors=errors)
    _report(on_progress, "validate_structure", "ok")

    _report(on_progress, "validate_nodes", "running")
    node_errors = required_param_problems(graph) + node_executor_validation_errors(graph)
    if node_errors:
        errors.extend(node_errors)
        _report(on_progress, "validate_nodes", "error", "; ".join(node_errors))
        return CompileResult(errors=errors)
    _report(on_progress, "validate_nodes", "ok")

    for need in needs:
        step_key = _candle_step_key(need)
        _report(on_progress, step_key, "running")

        if has_complete_coverage(need.provider, need.symbol, need.timeframe, start, end):
            _report(on_progress, step_key, "ok")
            continue

        if need.broker_account is None or need.broker_account.broker_id == "PAPER":
            _coverage_problem(
                step_key,
                f"Faltan velas de {need.symbol} {need.timeframe} y no hay un broker real "
                "conectado que pueda completarlas.",
            )
            continue

        ensure_full_coverage(need.broker_account, need.symbol, need.timeframe, start, end)
        if has_complete_coverage(need.provider, need.symbol, need.timeframe, start, end):
            _report(on_progress, step_key, "ok")
        else:
            _coverage_problem(step_key, _coverage_error(need, start, end))

    return CompileResult(errors=errors, warnings=warnings)
