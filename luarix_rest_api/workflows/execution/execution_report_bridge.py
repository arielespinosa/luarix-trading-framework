"""`handle_execution_report` -- puente entre los execution reports de
PaperBroker (formato Binance) y las dos rutas de gestión de una entrada
llenada: OCO (sin cambios de comportamiento -- camino ya existente,
`Broker.place_oco_order`) e independiente (Trade + Order, ver
`workflows/execution/position_manager.py`). Cuál de las dos se usa depende
de `order_mode` ("oco" por defecto, o "independent"), configurado por nodo
-- ver `workflows/execution/nodes/execution.py`.

Compartido por AMBOS caminos de dispatch -- antes de esto, esta lógica
SOLO existía dentro de `PaperBacktestRunner._on_execution_report`
(backtest); `dispatch.py` (en vivo) nunca enganchaba
`broker.on_execution_report` en absoluto, así que una entrada llenada EN
VIVO nunca recibía su OCO automáticamente (bug real, documentado en el plan
de "Trade: Entry+TP+SL"). Engancharlo acá lo arregla como subproducto de
esta feature -- decisión explícita del usuario.

`PaperBacktestRunner._on_execution_report` sigue hacienda su propio trabajo
backtest-only (BacktestStats, TradeEvent legacy, WS "backtest_*") ALREDEDOR
de esta función, usando el `ExecutionReportOutcome` que devuelve para saber
qué pasó -- ver ese archivo."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone as dt_timezone
from typing import TYPE_CHECKING

from app.core.models.signals import Side
from workflows.execution import position_manager
from workflows.execution.context_ns import internal_ns
from workflows.execution.exit_levels import resolve_exit_pair
from workflows.models.trade import Order, OrderRole, Trade

if TYPE_CHECKING:
    from app.brokers.base import Broker
    from workflows.models import WorkflowRun

logger = logging.getLogger(__name__)


@dataclass
class ExecutionReportOutcome:
    """Lo que el caller (backtest o vivo) necesita para su propio trabajo
    alrededor de esta función -- estadísticas/journal en backtest, nada
    extra en vivo por ahora."""

    kind: str  # "entry_fill" | "exit_fill" | "ignored"
    order_mode: str | None = None
    entry_id: str | None = None
    direction: str | None = None
    fill_price: float | None = None
    quantity: float | None = None
    sl_price: float | None = None
    tp_price: float | None = None
    exit_reason: str | None = None  # "TP" | "SL"
    event_time: datetime | None = None
    oco_list_id: str | None = None
    tranche_key: str | None = None
    tranche_group: dict | None = None
    trade: Trade | None = None


def _find_tranche_group(context: dict, order_id: str) -> tuple[str | None, dict | None]:
    for group_key, group in context.get("_internal", {}).get("_tranche_groups", {}).items():
        if order_id in group["order_ids"]:
            return group_key, group
    return None, None


def _cancel_pending_tranche_siblings(
    broker: "Broker", symbol: str, context: dict, tranche_key: str, tranche_group: dict, exclude_order_id: str
) -> None:
    """Cancela cualquier orden de ENTRADA de este grupo tranche que siga
    pendiente (LIMIT sin llenar) cuando otra ya cerró (TP o SL) -- mismo
    comportamiento que ya tenía `PaperBacktestRunner._on_execution_report`
    para OCO (docs/Estrategia Luis.md sección 9), ahora factorizado para que
    la rama independiente lo reuse tal cual, sin duplicar la lógica."""
    for sibling_id in tranche_group["order_ids"]:
        if sibling_id != exclude_order_id:
            broker.cancel_order(symbol, sibling_id)
    del internal_ns(context)["_tranche_groups"][tranche_key]


def _resolve_order_mode(context: dict, tranche_group: dict | None, broker: "Broker" = None) -> str:
    """Qué mecanismo protege esta posición: el OCO del exchange, o dos órdenes
    normales con el backend cancelando la hermana.

    Lo pedido por el grafo (`order_mode` del nodo stop-loss/take-profit) manda
    SALVO en un caso: si pide "oco" y el broker no tiene OCO nativo
    (`supports_oco`), se degrada a "independent" con un aviso en el log.

    Esto no es una preferencia, es lo único correcto: `Bitunix.place_oco_order`
    levanta `NotImplementedError`, y hasta ahora ese error saltaba DENTRO del
    manejo del fill -- o sea con la entrada ya llenada y la posición abierta
    sin ninguna protección, el peor momento posible. El camino independiente
    solo necesita `place_order`/`cancel_order`, que Bitunix sí tiene."""
    if tranche_group is not None:
        requested = tranche_group.get("order_mode", "oco")
        return _downgrade_if_no_oco(requested, broker)

    internal = internal_ns(context)
    sl_mode = internal.get("_pending_stop_loss_mode")
    tp_mode = internal.get("_pending_take_profit_mode")
    if sl_mode and tp_mode and sl_mode != tp_mode:
        # Grafo mal configurado: stop-loss y take-profit del mismo par
        # eligieron order_mode distinto -- cae a "oco" (el default de
        # siempre, nunca un cambio de comportamiento para un grafo que no
        # tocó esto) en vez de adivinar cuál de los dos vale. Ver la
        # "Revisión con pensamiento lateral" del plan.
        logger.warning(
            "order_mode mismatch entre stop-loss (%s) y take-profit (%s) -- usando 'oco'.", sl_mode, tp_mode
        )
        return _downgrade_if_no_oco("oco", broker)
    return _downgrade_if_no_oco(sl_mode or tp_mode or "oco", broker)


def _downgrade_if_no_oco(requested: str, broker: "Broker" = None) -> str:
    if requested != "oco" or broker is None or getattr(broker, "supports_oco", False):
        return requested
    logger.info(
        "%s no soporta OCO nativo -- TP y SL se colocan como dos órdenes normales y el backend "
        "cancela la hermana cuando una llena (mismo resultado, gestionado desde acá).",
        type(broker).__name__,
    )
    return "independent"


def handle_execution_report(run: "WorkflowRun", broker: "Broker", report: dict) -> ExecutionReportOutcome:
    exec_type = report["x"]
    if exec_type != "TRADE":
        return ExecutionReportOutcome(kind="ignored")

    order_id = str(report["i"])
    oco_list_id = str(report["g"]) if report.get("g") not in (-1, None) else None
    side = report["S"]
    fill_price = float(report["L"])
    qty = float(report["z"])
    event_time = datetime.fromtimestamp(report["T"] / 1000, tz=dt_timezone.utc)
    # El par sale del PROPIO report ("s", ver `ExecutionReportFactory.build`),
    # no de la estrategia: desde que los nodos de orden aceptan un `symbol`
    # propio (vacío = el de la estrategia, ver `nodes/_shared.resolve_symbol`),
    # una entrada puede haberse colocado en otro par -- y el OCO/SL/TP que
    # esta función coloca a continuación tiene que ir al MISMO par que la
    # entrada que acaba de llenar, o el broker lo rechaza (o peor: lo acepta
    # sobre un par que no tiene posición). Fallback a la estrategia para
    # cualquier broker cuyo report no traiga "s".
    symbol = report.get("s") or run.graph.strategy.symbol_id

    if oco_list_id is not None:
        return _handle_oco_exit_fill(run, broker, symbol, order_id, oco_list_id, report["o"], fill_price, event_time)

    independent_exit = (
        Order.objects.filter(
            trade__workflow_run=run, exchange_order_id=order_id, role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS],
        )
        .select_related("trade")
        .first()
    )
    if independent_exit is not None:
        return _handle_independent_exit_fill(run, broker, symbol, order_id, fill_price, event_time)

    return _handle_entry_fill(run, broker, symbol, order_id, side, fill_price, qty, event_time)


def _handle_oco_exit_fill(
    run: "WorkflowRun", broker: "Broker", symbol: str, order_id: str, oco_list_id: str,
    order_type: str, fill_price: float, event_time: datetime,
) -> ExecutionReportOutcome:
    """Salida de un OCO -- comportamiento SIN CAMBIOS: `PaperBroker.
    _cancel_other_leg` ya canceló la pierna hermana antes de que este report
    llegue acá. Solo se resuelve `entry_id`/limpieza de tranche/contador
    para que el caller (stats/journal en backtest) sepa qué pasó."""
    context = run.context_data
    entry_id = context.get("_internal", {}).get("_oco_entry_map", {}).get(oco_list_id)
    if not entry_id:
        return ExecutionReportOutcome(kind="ignored")

    exit_reason = "TP" if order_type == "LIMIT" else "SL"
    tranche_key, tranche_group = _find_tranche_group(context, entry_id)
    if tranche_group is not None:
        _cancel_pending_tranche_siblings(broker, symbol, context, tranche_key, tranche_group, exclude_order_id=entry_id)

    internal = internal_ns(context)
    internal["_open_positions_count"] = max(0, internal.get("_open_positions_count", 0) - 1)
    run.save(update_fields=["context_data"])

    return ExecutionReportOutcome(
        kind="exit_fill", order_mode="oco", entry_id=entry_id, exit_reason=exit_reason,
        fill_price=fill_price, event_time=event_time, tranche_key=tranche_key, tranche_group=tranche_group,
    )


def _handle_independent_exit_fill(
    run: "WorkflowRun", broker: "Broker", symbol: str, order_id: str, fill_price: float, event_time: datetime,
) -> ExecutionReportOutcome:
    trade = position_manager.handle_exit_fill(run, broker, order_id)
    tranche_key = trade.tranche_group_key if trade else None
    tranche_group = None
    context = run.context_data
    if trade is not None:
        # Mismo decremento que la rama OCO (`_handle_oco_exit_fill`) hace en
        # CUALQUIER salida (TP o SL) -- sin esto, MaxOpenPositionsExecutor
        # solo contaría hacia arriba para trades en modo independiente.
        internal = internal_ns(context)
        internal["_open_positions_count"] = max(0, internal.get("_open_positions_count", 0) - 1)
        if tranche_key:
            tranche_group = context.get("_internal", {}).get("_tranche_groups", {}).get(tranche_key)
            if tranche_group is not None:
                entry_order = trade.entry_order
                exclude_id = entry_order.exchange_order_id if entry_order else order_id
                _cancel_pending_tranche_siblings(broker, symbol, context, tranche_key, tranche_group, exclude_order_id=exclude_id)
        run.save(update_fields=["context_data"])

    return ExecutionReportOutcome(
        kind="exit_fill", order_mode="independent",
        entry_id=trade.entry_order.exchange_order_id if trade and trade.entry_order else order_id,
        exit_reason=trade.exit_reason if trade else None, fill_price=fill_price, event_time=event_time,
        tranche_key=tranche_key, tranche_group=tranche_group, trade=trade,
    )


def _handle_entry_fill(
    run: "WorkflowRun", broker: "Broker", symbol: str, order_id: str, side: str,
    fill_price: float, qty: float, event_time: datetime,
) -> ExecutionReportOutcome:
    direction = "LONG" if side == "BUY" else "SHORT"
    context = run.context_data
    internal = internal_ns(context)
    tranche_key, tranche_group = _find_tranche_group(context, order_id)

    if tranche_group is not None:
        sl_plan = tranche_group.get("sl")
        tp_plan = tranche_group.get("tp")
    else:
        sl_plan = internal.get("_pending_stop_loss")
        tp_plan = internal.get("_pending_take_profit")

    # ACÁ es donde el TP/SL deja de ser una receta y se convierte en un
    # precio, con el `fill_price` REAL de la entrada que acaba de llenar --
    # no con el cierre de la vela en que se colocó la orden, que es lo que se
    # hacía antes y dejaba los niveles anclados a un precio sin relación con
    # la entrada (ver `workflows/execution/exit_levels.py`). En un grupo de
    # tramos esto además da un nivel DISTINTO por tramo, que es lo correcto:
    # cada uno llenó a su propio precio.
    sl_level, tp_level = resolve_exit_pair(sl_plan, tp_plan, is_buy=side == "BUY", fill_price=fill_price)
    order_mode = _resolve_order_mode(context, tranche_group, broker)

    outcome = ExecutionReportOutcome(
        kind="entry_fill", order_mode=order_mode, entry_id=order_id, direction=direction,
        fill_price=fill_price, quantity=qty, sl_price=sl_level, tp_price=tp_level,
        event_time=event_time, tranche_key=tranche_key, tranche_group=tranche_group,
    )

    # `_open_positions_count` (leído por MaxOpenPositionsExecutor) sube en
    # CUALQUIER fill de entrada, tenga o no sl/tp pendiente -- comportamiento
    # sin cambios respecto al `_on_execution_report` original. Lo único
    # condicional a sl/tp es la colocación real de la salida (OCO o
    # independiente) más abajo.
    internal["_open_positions_count"] = internal.get("_open_positions_count", 0) + 1

    # La BD registra el fill en los DOS modos, no solo en el independiente:
    # con OCO nativo la posición existía en el exchange y no dejaba rastro
    # ninguno en `Trade`. Además fija el `entry_price` REAL (el que se guardó
    # al colocar era el pedido, que con slippage o una market order no es el
    # mismo).
    filled_trade = position_manager.mark_entry_filled(run, order_id, fill_price, event_time)
    if filled_trade is not None:
        outcome.trade = filled_trade

    if sl_level is None or tp_level is None:
        run.save(update_fields=["context_data"])
        return outcome  # nada pendiente que colocar -- ej. market-order suelto sin stop-loss/take-profit conectado

    if order_mode == "independent":
        trade = (
            Trade.objects.filter(workflow_run=run, orders__role=OrderRole.ENTRY, orders__exchange_order_id=order_id)
            .first()
        )
        if trade is None:
            # Sin fila `Trade` no hay dónde colgar el TP/SL ni con qué
            # cancelar la hermana después. Desde que `market-order`/
            # `limit-order` registran TODA entrada al colocarla
            # (`nodes/execution.py::_record_entry`) esto solo puede pasar con
            # una entrada colocada antes de ese cambio, o si el registro en la
            # BD falló mientras la orden sí se colocó. Se avisa fuerte: la
            # posición está abierta y se queda sin proteger.
            logger.error(
                "Entrada %s (%s) llenó pero no tiene fila Trade en la BD -- no se pueden colocar TP/SL. "
                "La posición queda SIN PROTECCIÓN; revisar a mano en el exchange.",
                order_id, symbol,
            )
        else:
            position_manager.open_independent_trade(run, broker, trade, tp_price=tp_level, sl_price=sl_level)
            outcome.trade = trade
    else:
        closing_side = Side.SELL if side == "BUY" else Side.BUY
        new_oco_list_id, _, _ = broker.place_oco_order(
            symbol=symbol, side=closing_side, quantity=qty,
            take_profit_price=tp_level, stop_price=sl_level, stop_limit_price=sl_level,
        )
        internal.setdefault("_oco_entry_map", {})[str(new_oco_list_id)] = order_id
        outcome.oco_list_id = str(new_oco_list_id)
        if filled_trade is not None:
            # Los niveles quedan también en la BD con OCO nativo: la
            # protección la gestiona el exchange, pero "a qué precio está mi
            # TP" es una pregunta que se hace desde la app, no desde Binance.
            filled_trade.tp_price = tp_level
            filled_trade.sl_price = sl_level
            filled_trade.metadata = {**(filled_trade.metadata or {}), "oco_list_id": str(new_oco_list_id)}
            filled_trade.save(update_fields=["tp_price", "sl_price", "metadata"])

    if tranche_group is None:
        internal.pop("_pending_stop_loss", None)
        internal.pop("_pending_take_profit", None)
        internal.pop("_pending_stop_loss_mode", None)
        internal.pop("_pending_take_profit_mode", None)
    run.save(update_fields=["context_data"])
    return outcome
