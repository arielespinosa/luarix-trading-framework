"""`PositionManager` -- dueño de la lógica de "órdenes independientes"
(Entry+TP+SL como 3 `Order` propias, ver `workflows/models/trade.py`), el
camino PARALELO a OCO que un grafo/nodo puede elegir explícitamente vía
`order_mode="independent"`. OCO sigue existiendo sin cambios.

Broker-agnóstico a propósito (regla del proyecto): solo llama a
`Broker.place_order()`/`Broker.cancel_order()`, los dos métodos abstractos
que YA existen e implementa todo broker funcional -- nunca ramifica por tipo
de broker concreto. Ver el plan de "Trade: Entry+TP+SL"."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.utils import timezone

from app.brokers.base import Broker
from app.core.models.orders import OrderRequest
from app.core.models.orders import OrderType as CoreOrderType
from app.core.models.signals import Side
from brokers.models.order import OrderStatusChoices
from core.choices import SideChoices
from workflows.models.trade import Order, OrderRole, Trade, TradeExitReasonChoices, TradeStatus

if TYPE_CHECKING:
    from workflows.models import WorkflowNode, WorkflowRun

logger = logging.getLogger(__name__)


def _opposite_side(side: str) -> Side:
    return Side.SELL if side == SideChoices.BUY else Side.BUY


def trade_market(trade: Trade) -> str:
    """"spot" o "futures" de este Trade, guardado en `metadata` al crearlo.

    Importa al CANCELAR: en Bitunix las dos cuentas viven en APIs distintas
    (`fapi.bitunix.com` para derivados), así que cancelar el TP de una
    posición de futuros por la vía de spot no encuentra la orden y devuelve un
    OK falso -- la pierna hermana se quedaría viva en el exchange después de
    que la otra llenó, que es exactamente el escenario que el OCO gestionado
    por el backend existe para evitar."""
    return str((trade.metadata or {}).get("market") or "spot")


def create_pending_trade(
    run: "WorkflowRun",
    *,
    symbol: str,
    side: str,
    quantity: float,
    entry_price: float | None,
    entry_client_order_id: str,
    entry_exchange_order_id: str | None,
    entry_order_type: str = "LIMIT",
    node: "WorkflowNode | None" = None,
    market: str = "spot",
    tp_price: float | None = None,
    sl_price: float | None = None,
    venue: str = "paper",
) -> Trade:
    """Crea el `Trade` en PENDING + su `Order(role=ENTRY)` asociado, en el
    momento en que se coloca la orden de entrada -- todavía no hay TP/SL.

    Idempotente por `entry_exchange_order_id`: `stop-loss` y `take-profit`
    (dos nodos separados para el mismo par de salida, ver `execution.py`)
    pueden ambos llamar esto en la misma pasada -- solo la primera llamada
    crea la fila, la segunda encuentra la ya creada y la devuelve tal cual.

    `entry_client_order_id` llega de los callers como el id de orden crudo
    que el broker (real o `PaperBroker`) generó para ESTA pasada -- para
    `PaperBroker` eso es un entero secuencial que arranca en 1 en cada
    `WorkflowRun` nuevo (`app/brokers/paper.py::EngineState.next_order_id`),
    así que el mismo valor se repite entre corridas distintas. `Order.
    client_order_id` es único a nivel de TABLA (no por run), así que
    guardarlo crudo revienta con un `IntegrityError` de clave duplicada en
    cuanto una estrategia se corre más de una vez (bug real, atrapado
    corriendo Execute Cascade repetidas veces sobre la misma estrategia
    recién sembrada). Prefijar con `run.pk` (único de verdad en toda la
    tabla) lo hace único sin tocar el broker ni el chequeo de idempotencia
    de arriba, que sigue usando `entry_exchange_order_id` sin prefijo."""
    entry_client_order_id = f"run{run.pk}-{entry_client_order_id}"
    if entry_exchange_order_id:
        existing = Trade.objects.filter(
            workflow_run=run, orders__role=OrderRole.ENTRY, orders__exchange_order_id=entry_exchange_order_id,
        ).first()
        if existing is not None:
            return existing

    trade = Trade.objects.create(
        workflow_run=run,
        strategy=run.graph.strategy,
        symbol=symbol,
        side=side,
        status=TradeStatus.PENDING,
        quantity=quantity,
        entry_price=entry_price,
        entry_node=node,
        signal_time=timezone.now(),
        # Niveles YA adjuntos a la orden en el exchange (Bitunix futuros los
        # acepta dentro del propio `place_order`). Se guardan al COLOCAR, no
        # al llenar, porque a partir de ahora el exchange es quien los
        # gestiona -- ver `exits_attached` en metadata, abajo.
        tp_price=tp_price,
        sl_price=sl_price,
        # `market` en metadata y no como columna: lo necesita `cancel_order`
        # (en Bitunix, spot y futuros son APIs distintas -- cancelar el TP de
        # una posición de futuros por la vía de spot no encuentra nada y
        # devuelve un OK falso), y no justifica una migración de esquema para
        # un dato que solo se lee al cancelar.
        # `exits_attached`: el TP/SL viajaron DENTRO de la orden de entrada y
        # los gestiona el exchange. Es lo que le dice a
        # `execution_report_bridge._handle_entry_fill` que NO coloque un TP y
        # un SL por su cuenta cuando esta entrada llene. Sin esta marca se
        # colocarían dos veces -- y en modo HEDGE la segunda tanda abre
        # posiciones contrarias en vez de cerrar (el bug de `docs/plans/bugs.md`).
        # `venue`: "real" si esta orden salió DE VERDAD al exchange, "paper" si
        # la recibió el simulador. Sin esto, un `exchange_order_id` no dice de
        # cuál de los dos mundos viene -- el del PaperBroker es un contador que
        # arranca en 1 (`app/brokers/paper.py`).
        #
        # ⚠ Lo necesita `order_tracker.poll_graph`: reconcilia contra el broker
        # REAL todas las órdenes vivas del run, y a una orden de papel ("1")
        # Bitunix responde "no la encuentro", que el tracker interpreta como
        # LLENADA -- y acto seguido intenta colocar TP/SL reales contra una
        # posición que no existe. Eso es lo que producía el `10002 Parameter
        # error`. Ver `docs/plans/bugs.md`.
        metadata={
            "market": market,
            "exits_attached": tp_price is not None or sl_price is not None,
            "venue": venue,
        },
    )
    Order.objects.create(
        trade=trade,
        role=OrderRole.ENTRY,
        symbol=symbol,
        side=side,
        order_type=entry_order_type,
        quantity=quantity,
        price=entry_price,
        client_order_id=entry_client_order_id,
        exchange_order_id=entry_exchange_order_id,
    )
    return trade


def mark_entry_filled(run: "WorkflowRun", exchange_order_id: str, fill_price: float, event_time=None) -> Trade | None:
    """La entrada llenó: se anota el precio REAL en la BD.

    Se llama en los DOS modos (OCO nativo e independiente), a diferencia de
    `open_independent_trade`. La razón es que la BD tiene que reflejar lo que
    pasó de verdad aunque la protección la gestione el exchange: hasta ahora
    una posición abierta bajo OCO nativo no dejaba ni rastro en `Trade`, y el
    `entry_price` guardado al COLOCAR la orden era el precio pedido, no el
    obtenido (que en una market order o con slippage no son el mismo).

    Devuelve `None` si no hay fila -- ver el aviso en
    `execution_report_bridge._handle_entry_fill`."""
    order = (
        Order.objects.filter(
            trade__workflow_run=run, role=OrderRole.ENTRY, exchange_order_id=str(exchange_order_id),
        )
        .select_related("trade")
        .first()
    )
    if order is None:
        return None

    filled_at = event_time or timezone.now()
    order.status = OrderStatusChoices.FILLED
    order.fill_price = fill_price
    order.filled_at = filled_at
    order.save(update_fields=["status", "fill_price", "filled_at"])

    trade = order.trade
    trade.entry_price = fill_price
    trade.fill_time = filled_at
    if trade.status == TradeStatus.PENDING:
        trade.status = TradeStatus.ACTIVE
    trade.save(update_fields=["entry_price", "fill_time", "status"])
    return trade


def open_independent_trade(run: "WorkflowRun", broker: Broker, trade: Trade, tp_price: float, sl_price: float) -> Trade:
    """La entrada de `trade` llenó -- coloca TP (LIMIT) y SL (STOP_LOSS_LIMIT)
    como órdenes independientes (lado opuesto al de la entrada, mismo
    criterio que ya usa la colocación reactiva de OCO en
    `PaperBacktestRunner._on_execution_report`), y pasa el Trade a ACTIVE."""
    exit_side = _opposite_side(trade.side)
    quantity = trade.quantity or 0.0
    market = trade_market(trade)

    # `reduce_only=True` en AMBAS patas: esto es una SALIDA de una posición ya
    # abierta, no una entrada nueva. En un exchange con modo cobertura (HEDGE)
    # la distinción no es cosmética -- sin ella, el take-profit de un largo
    # (un SELL) abre un corto independiente en vez de cerrar el largo. Pasó de
    # verdad, con dinero real; ver `docs/plans/bugs.md`. Los brokers que no
    # tienen el concepto simplemente ignoran el campo.
    tp_request = OrderRequest(
        symbol=trade.symbol, side=exit_side, quantity=quantity,
        order_type=CoreOrderType.LIMIT, price=tp_price, market=market,
        reduce_only=True,
    )
    tp_ack, _ = broker.place_order(tp_request)
    Order.objects.create(
        trade=trade, role=OrderRole.TAKE_PROFIT, symbol=trade.symbol, side=exit_side.value,
        order_type=CoreOrderType.LIMIT.value, quantity=quantity, price=tp_price,
        client_order_id=tp_request.client_order_id, exchange_order_id=tp_ack.exchange_order_id,
    )

    sl_request = OrderRequest(
        symbol=trade.symbol, side=exit_side, quantity=quantity,
        order_type=CoreOrderType.STOP_LOSS_LIMIT, price=sl_price, stop_price=sl_price,
        market=market, reduce_only=True,
    )
    sl_ack, _ = broker.place_order(sl_request)
    Order.objects.create(
        trade=trade, role=OrderRole.STOP_LOSS, symbol=trade.symbol, side=exit_side.value,
        order_type=CoreOrderType.STOP_LOSS_LIMIT.value, quantity=quantity, price=sl_price, stop_price=sl_price,
        client_order_id=sl_request.client_order_id, exchange_order_id=sl_ack.exchange_order_id,
    )

    trade.status = TradeStatus.ACTIVE
    trade.tp_price = tp_price
    trade.sl_price = sl_price
    trade.fill_time = timezone.now()
    trade.save(update_fields=["status", "tp_price", "sl_price", "fill_time"])
    return trade


def _compute_pnl(trade: Trade, exit_price: float) -> tuple[float | None, float | None]:
    if not trade.entry_price or not trade.quantity:
        return None, None
    direction = 1 if trade.side == SideChoices.BUY else -1
    raw_pnl = (exit_price - trade.entry_price) * trade.quantity * direction
    cost = trade.entry_price * trade.quantity
    pnl_pct = (raw_pnl / cost * 100) if cost else 0.0
    return raw_pnl, pnl_pct


def handle_exit_fill(run: "WorkflowRun", broker: Broker, filled_exchange_order_id: str) -> Trade | None:
    """Una orden TP o SL independiente llenó -- cancela la HERMANA (la otra
    orden de salida del mismo Trade) y cierra el Trade. Devuelve `None` si
    `filled_exchange_order_id` no corresponde a ninguna orden TP/SL
    independiente de este `run` (ej. es un fill de OCO, o de otro run)."""
    order = (
        Order.objects.filter(
            trade__workflow_run=run,
            exchange_order_id=str(filled_exchange_order_id),
            role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS],
        )
        .select_related("trade")
        .first()
    )
    if order is None:
        return None

    trade = order.trade
    if trade.status != TradeStatus.ACTIVE:
        # Ya cerrado/cancelado -- no reprocesar (ej. reportes duplicados).
        return trade

    order.status = OrderStatusChoices.FILLED
    order.fill_price = order.price
    order.filled_at = timezone.now()
    order.save(update_fields=["status", "fill_price", "filled_at"])

    # ESTO es el "OCO gestionado por el backend": el exchange no sabe que
    # estas dos órdenes son hermanas, así que cuando una llena somos nosotros
    # los que cancelamos la otra. El `trade` es el id de grupo compartido.
    sibling = trade.orders.exclude(pk=order.pk).filter(role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS]).first()
    if sibling is not None and sibling.exchange_order_id:
        try:
            broker.cancel_order(trade.symbol, sibling.exchange_order_id, trade_market(trade))
        except Exception:
            # Se marca CANCELED igualmente y se sigue cerrando el Trade: si la
            # cancelación falló porque la orden ya no existía (llenó a la vez,
            # la canceló otro proceso), insistir no arregla nada; y si falló
            # por red, dejar el Trade ACTIVE para siempre es peor -- el
            # tracker lo reconciliará en la próxima pasada.
            logger.exception(
                "No se pudo cancelar la pierna hermana %s del trade %s -- se cierra el trade igualmente.",
                sibling.exchange_order_id, trade.pk,
            )
        sibling.status = OrderStatusChoices.CANCELED
        sibling.save(update_fields=["status"])

    is_tp = order.role == OrderRole.TAKE_PROFIT
    exit_price = order.price if is_tp else (order.stop_price or order.price)
    pnl, pnl_pct = _compute_pnl(trade, exit_price)

    trade.status = TradeStatus.CLOSED_TP if is_tp else TradeStatus.CLOSED_SL
    trade.exit_reason = TradeExitReasonChoices.TP if is_tp else TradeExitReasonChoices.SL
    trade.exit_price = exit_price
    trade.exit_time = timezone.now()
    trade.pnl = pnl
    trade.pnl_pct = pnl_pct
    trade.save(update_fields=["status", "exit_reason", "exit_price", "exit_time", "pnl", "pnl_pct"])
    return trade


def revert_phantom_entry_fill(broker: Broker, trade: Trade) -> Trade:
    """Deshace un fill de entrada que NUNCA ocurrió -- el inverso exacto de
    `mark_entry_filled`.

    Existe por un fallo concreto, no como precaución teórica:
    `BitunixBroker.get_order_status` deducía el estado de una orden de
    futuros mirando si seguía en la lista de PENDIENTES, y daba por LLENADA
    toda orden ausente de ella. Una orden cancelada a mano en la app de
    Bitunix también desaparece de esa lista, así que el tracker la marcaba
    FILLED y abría un `Trade` en ACTIVE por una posición que jamás existió.
    Peor: a partir de ahí la orden dejaba de estar "viva", y ninguna
    reconciliación posterior volvía a mirarla -- el estado falso quedaba
    congelado. Ver `docs/plans/bugs.md` y los tres cortos de LTCUSDT.

    Con el estado ya arreglado en origen, esta función es la que repara lo
    que aquel fallo dejó escrito. Deja:

    · la orden de entrada en CANCELED, sin `fill_price` ni `filled_at` (no
      hubo precio de ejecución: inventarlo era el problema);
    · el `Trade` en CANCELLED, sin `fill_time`;
    · cualquier TP/SL que se hubiera colocado apoyándose en ese fill
      fantasma, cancelado en el exchange y en la BD -- son órdenes que
      protegen una posición inexistente, y en modo HEDGE una de ellas no
      cierra nada: ABRE una posición contraria.

    No toca el P&L porque no hay ninguno que tocar: una entrada que no llenó
    no tiene resultado."""
    entry = trade.entry_order
    if entry is not None:
        entry.status = OrderStatusChoices.CANCELED
        entry.fill_price = None
        entry.filled_at = None
        entry.save(update_fields=["status", "fill_price", "filled_at"])

    for exit_order in trade.orders.filter(role__in=[OrderRole.TAKE_PROFIT, OrderRole.STOP_LOSS]):
        if exit_order.status not in (OrderStatusChoices.NEW, OrderStatusChoices.PARTIALLY_FILLED):
            continue
        if exit_order.exchange_order_id:
            try:
                broker.cancel_order(trade.symbol, exit_order.exchange_order_id, trade_market(trade))
            except Exception:
                # Se marca CANCELED igualmente, mismo criterio que
                # `handle_exit_fill` con la pierna hermana: si falló porque
                # la orden ya no existe, insistir no arregla nada; si falló
                # por red, dejar la BD diciendo que hay un TP vivo contra una
                # posición inexistente es peor. Queda el aviso con el id para
                # poder revisarlo a mano en el exchange.
                logger.exception(
                    "No se pudo cancelar la salida %s (%s) del trade %s, colocada sobre un fill fantasma "
                    "-- se marca CANCELED en la BD igualmente; revisar a mano en el exchange.",
                    exit_order.exchange_order_id, exit_order.role, trade.pk,
                )
        exit_order.status = OrderStatusChoices.CANCELED
        exit_order.save(update_fields=["status"])

    trade.status = TradeStatus.CANCELLED
    trade.fill_time = None
    trade.save(update_fields=["status", "fill_time"])
    return trade


def cancel_pending_trade(run: "WorkflowRun", broker: Broker, trade: Trade) -> Trade:
    """La entrada de `trade` nunca llenó -- cancela la orden de entrada
    todavía abierta y pasa el Trade a CANCELLED."""
    entry = trade.entry_order
    if entry is not None and entry.exchange_order_id and trade.status == TradeStatus.PENDING:
        broker.cancel_order(trade.symbol, entry.exchange_order_id, trade_market(trade))
        entry.status = OrderStatusChoices.CANCELED
        entry.save(update_fields=["status"])
    trade.status = TradeStatus.CANCELLED
    trade.save(update_fields=["status"])
    return trade
