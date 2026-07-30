"""Cómo se entera el backend de que una orden REAL se ejecutó.

# El agujero que tapa

`execution_report_bridge.handle_execution_report` tiene toda la lógica del
ciclo de vida de una posición: la entrada llena -> coloca TP y SL; el TP
llena -> cancela el SL y cierra el `Trade`. Pero solo se disparaba desde
`broker.on_execution_report`, y ese callback SOLO existía enganchado al
`PaperBroker` (`dispatch.py`, `paper_runner.py`).

O sea: en backtest y con el simulador funcionaba todo; contra Bitunix o
Binance de verdad, la orden se colocaba y ahí se quedaba. Nadie preguntaba
nunca si había llenado, así que el TP y el SL no se colocaban jamás y la
posición quedaba desnuda en el exchange. Ningún error, ningún log: solo
silencio.

Los brokers reales tampoco ayudan: Bitunix no tiene stream de datos de
usuario, y en `app/brokers/market_data/binance.py` el `start_user_socket` está
comentado. Así que la vía universal es preguntar.

# Cómo funciona

Este módulo hace polling sobre lo que el motor YA registró en la base de
datos -- `Trade` + `Order`, escritos por `nodes/execution.py::_record_entry`
en cuanto la orden se coloca. Para cada orden nuestra que sigue marcada como
viva, le pregunta al broker su estado; si ya no está viva, sintetiza un
execution report con el MISMO shape que emite el `PaperBroker`
(`ExecutionReportFactory`, que imita a Binance a propósito) y lo pasa por
`handle_execution_report`.

El resultado es que el camino real y el simulado comparten exactamente la
misma lógica de negocio. Este módulo no sabe nada de TP, SL ni OCO: solo sabe
detectar "esta orden cambió de estado" y avisar.

# Dónde corre

Dentro del worker `manage.py run_live_market_feeds` (ver
`workflows/execution/live_manager.py`), que ya es un proceso de vida larga
con su propio bucle de re-sincronización. No es una tarea Celery: el ritmo lo
marca el reloj, no un evento.

Consecuencia práctica que conviene tener clara: **si ese worker no está
corriendo, nadie coloca los TP/SL de una entrada que llena.** Un click de
"Execute" en el builder coloca la orden y termina; el proceso de Django que
atendió la petición muere y no vigila nada.
"""

from __future__ import annotations

import logging

from app.core.models.orders import OrderStatus
from django.utils import timezone

from brokers.models.order import OrderStatusChoices
from workflows.execution.execution_report_bridge import handle_execution_report
from workflows.execution.position_manager import trade_market
from workflows.models import WorkflowGraph, WorkflowGraphStatus
from workflows.models.trade import Order, OrderRole, TradeStatus

logger = logging.getLogger(__name__)

# Estados de `Order` que significan "esta orden puede seguir viva en el
# exchange, hay que preguntar por ella".
_LIVE_STATUSES = (OrderStatusChoices.NEW, OrderStatusChoices.PARTIALLY_FILLED)

# `Trade` en los que todavía puede pasar algo: PENDING (esperando que la
# entrada llene) y ACTIVE (posición abierta esperando TP o SL).
_OPEN_TRADE_STATUSES = (TradeStatus.PENDING, TradeStatus.ACTIVE)


def _synthetic_fill_report(order: Order, fill_price: float) -> dict:
    """Un execution report con el shape que `handle_execution_report` espera.

    Solo las claves que esa función lee (`x`, `i`, `g`, `S`, `L`, `z`, `T`,
    `s`, `o`), no las 30 del mensaje real de Binance: inventar el resto sería
    fingir una precisión que no tenemos.

    `g: -1` = "no pertenece a un OCO nativo". Correcto por construcción: las
    órdenes que este módulo vigila son las que el backend colocó una a una
    (camino independiente). Un OCO NATIVO lo gestiona el propio exchange y sus
    fills no necesitan que nadie los persiga -- si algún día hay que
    reconciliarlos también, el `oco_list_id` está en `Trade.metadata`."""
    return {
        "x": "TRADE",
        "i": order.exchange_order_id,
        "g": -1,
        "s": order.symbol,
        "S": order.side,
        "o": order.order_type,
        "L": fill_price,
        "z": order.quantity,
        "T": int(timezone.now().timestamp() * 1000),
    }


def _expected_fill_price(order: Order) -> float:
    """A qué precio damos por llenada esta orden.

    Aproximación deliberada: un LIMIT llena a su precio y un STOP_LOSS_LIMIT
    en su disparo, que es lo que ya asume `PaperBroker._fill` y lo que
    `position_manager.handle_exit_fill` usa para el P&L. El precio EXACTO
    exigiría un endpoint de trades por orden distinto en cada broker; la
    diferencia es el slippage, y preferimos un P&L con esa imprecisión
    conocida antes que no cerrar el trade.

    Anotado como deuda a propósito: cuando `get_order_status` devuelva también
    el precio medio de ejecución, sale de aquí."""
    return float(order.fill_price or order.price or order.stop_price or 0.0)


def _broker_for_graph(graph: WorkflowGraph):
    """El broker REAL de este grafo, o `None` si no tiene ninguno.

    Misma escalera de resolución que usan los nodos de cuenta
    (`nodes/execution.py::_account_context`): el sub-nodo Broker del On Candle
    y, si no, `graph.data_broker_account`. Devuelve `None` para un grafo que
    solo opera contra el simulador -- ahí no hay nada que vigilar, porque los
    fills del `PaperBroker` ya llegan por `on_execution_report` en el momento
    en que ocurren.

    Los imports van dentro: `live_manager` importa `dispatch` -> `engine` ->
    los nodos, y este módulo lo importa `live_manager` a su vez. Mismo patrón
    que ya usan `nodes/execution.py::_account_context` y
    `nodes/_shared.py::resolve_df` por la misma razón."""
    from marketdata.services import instantiate_broker
    from workflows.execution.live_manager import resolve_broker_account_for_on_candle

    for trigger in graph.nodes.filter(type_id="on-candle"):
        account = resolve_broker_account_for_on_candle(trigger, graph)
        if account is not None and account.broker_id != "PAPER":
            return instantiate_broker(account)
    return None


def _reconcile_order(run, broker, order: Order) -> str | None:
    """Pregunta por UNA orden y, si cambió, dispara el manejo del fill.

    Devuelve una etiqueta de lo que pasó (para el log del llamador) o `None`
    si sigue viva."""
    market = trade_market(order.trade)
    try:
        status = broker.get_order_status(order.symbol, order.exchange_order_id, market)
    except Exception:
        # Una consulta fallida NO es un fill. Se registra y se vuelve a
        # intentar en la siguiente pasada: dar por llenada una orden por un
        # error de red colocaría un TP/SL contra una posición que no existe.
        logger.exception(
            "No se pudo consultar el estado de la orden %s (%s) -- se reintentará.",
            order.exchange_order_id, order.symbol,
        )
        return None

    if status in (OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED):
        return None

    if status == OrderStatus.CANCELED:
        # Cancelada por fuera del motor (a mano en el exchange, o por el
        # propio exchange). Se refleja y no se toca nada más -- no hay fill
        # que procesar.
        order.status = OrderStatusChoices.CANCELED
        order.save(update_fields=["status"])
        if order.role == OrderRole.ENTRY and order.trade.status == TradeStatus.PENDING:
            order.trade.status = TradeStatus.CANCELLED
            order.trade.save(update_fields=["status"])
        return f"{order.role} {order.exchange_order_id} cancelada en el exchange"

    # FILLED (o REJECTED, que el bridge no distingue y trata como cierre).
    report = _synthetic_fill_report(order, _expected_fill_price(order))
    outcome = handle_execution_report(run, broker, report)
    return f"{order.role} {order.exchange_order_id} llenó -> {outcome.kind}"


def poll_graph(graph: WorkflowGraph) -> list[str]:
    """Reconcilia todas las órdenes vivas de un grafo. Devuelve las novedades."""
    run = graph.active_run
    if run is None:
        return []

    broker = _broker_for_graph(graph)
    if broker is None:
        return []

    ordenes = list(
        Order.objects.filter(
            trade__workflow_run=run,
            trade__status__in=_OPEN_TRADE_STATUSES,
            status__in=_LIVE_STATUSES,
            exchange_order_id__isnull=False,
        )
        .exclude(exchange_order_id="")
        .select_related("trade")
    )
    # Las ENTRADAS primero, las salidas después: si en la misma pasada una
    # entrada llena Y su TP también (perfectamente posible con un polling de
    # 15s sobre velas de 4h), procesar la entrada antes es lo que hace que el
    # TP EXISTA para poder detectarlo -- lo crea `handle_execution_report` al
    # manejar el fill de la entrada. Al revés, el TP no estaría en la BD
    # todavía y se perdería la vuelta.
    ordenes.sort(key=lambda o: (0 if o.role == OrderRole.ENTRY else 1, o.pk))

    # Solo se le pregunta al exchange por órdenes que SALIERON al exchange.
    # Una entrada que recibió el `PaperBroker` tiene un `exchange_order_id`
    # que es un contador local ("1"), indistinguible a simple vista de uno
    # real -- y preguntarle a Bitunix por la orden "1" devuelve "no la
    # encuentro", que este módulo interpreta (correctamente, para una orden
    # real) como LLENADA. A partir de ahí el bridge intentaba colocar un TP/SL
    # REAL contra una posición que nunca existió: ese era el `10002 Parameter
    # error`. Un grafo en vivo mezcla los dos mundos con más facilidad de la
    # que parece -- `dispatch_manual` reutiliza el `active_run` del grafo LIVE
    # y coloca contra el simulador, así que un "Run" manual deja órdenes de
    # papel dentro del run en vivo. Ver `docs/plans/bugs.md`.
    #
    # `!= "real"` y no `== "paper"` a propósito: los Trades creados antes de
    # que existiera esta marca no tienen `venue`, y para ésos lo seguro es NO
    # mandarlos al exchange.
    ordenes = [o for o in ordenes if (o.trade.metadata or {}).get("venue") == "real"]

    novedades = []
    for order in ordenes:
        # Se re-lee el trade en cada iteración porque la iteración anterior
        # pudo haberlo cerrado (el TP llenó y `handle_exit_fill` canceló el
        # SL): preguntar por una orden que acabamos de cancelar nosotros solo
        # gasta una llamada a la API.
        order.trade.refresh_from_db()
        if order.trade.status not in _OPEN_TRADE_STATUSES:
            continue
        order.refresh_from_db()
        if order.status not in _LIVE_STATUSES:
            continue
        novedad = _reconcile_order(run, broker, order)
        if novedad:
            novedades.append(f"[{graph.strategy.name}] {novedad}")
    return novedades


def poll_all_live_graphs() -> list[str]:
    """Una pasada de reconciliación sobre todos los grafos desplegados.

    Es el punto de entrada que llama `LiveFeedManager`. No levanta nunca: un
    grafo que falla no puede impedir que los demás se reconcilien."""
    novedades = []
    graphs = (
        WorkflowGraph.objects.filter(status=WorkflowGraphStatus.LIVE)
        .select_related("strategy", "data_broker_account")
        .prefetch_related("nodes")
    )
    for graph in graphs:
        try:
            novedades.extend(poll_graph(graph))
        except Exception:
            logger.exception("order_tracker: fallo reconciliando el grafo %s", graph.pk)
    return novedades
