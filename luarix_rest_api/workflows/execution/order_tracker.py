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
from workflows.execution import position_manager
from workflows.execution.position_manager import trade_market
from workflows.models import WorkflowGraph, WorkflowGraphStatus, WorkflowRunMode
from workflows.models.trade import Order, OrderRole, Trade, TradeStatus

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


def real_broker_account_for_graph(graph: WorkflowGraph, node=None):
    """La `BrokerAccount` REAL de este grafo, o `None` si no tiene ninguna.

    Misma escalera de resolución que usan los nodos de cuenta
    (`nodes/execution.py::_account_context`), de lo más específico a lo más
    general:

    1. El sub-nodo Broker enchufado a `node` -- el nodo que COLOCÓ la orden,
       cuando quien llama sabe cuál fue (`Trade.entry_node`). Es el único
       camino que acierta con el patrón "Execute up to" del builder, donde el
       usuario cablea el broker directamente al nodo de orden y el On Candle
       puede no tener ninguno.
    2. El sub-nodo Broker de cualquier On Candle del grafo.
    3. El sub-nodo Broker de CUALQUIER otro nodo que tenga uno. Sin este
       escalón, un grafo probado solo con "Execute up to" (broker cableado al
       nodo de orden, On Candle pelado) se reportaba como "esta estrategia no
       tiene exchange conectado" en la UI aunque hubiera colocado órdenes
       reales.
    4. `graph.data_broker_account`, el fallback a nivel de grafo entero.

    `None` para un grafo que solo opera contra el simulador -- ahí no hay nada
    que reconciliar, porque los fills del `PaperBroker` ya llegan por
    `on_execution_report` en el momento en que ocurren.

    Los imports van dentro: `live_manager` importa `dispatch` -> `engine` ->
    los nodos, y este módulo lo importa `live_manager` a su vez. Mismo patrón
    que ya usan `nodes/execution.py::_account_context` y
    `nodes/_shared.py::resolve_df` por la misma razón."""
    from workflows.execution.live_manager import (
        connected_broker_subnode,
        resolve_broker_account_for_on_candle,
    )

    candidates = ([node] if node is not None else []) + list(graph.nodes.filter(type_id="on-candle"))
    # Los DEMÁS nodos con un sub-nodo Broker cableado. Se sacan de las aristas
    # en UNA query (`target_port="broker"` es justo lo que
    # `connected_broker_subnode` busca) en vez de preguntarle nodo por nodo al
    # grafo entero, que es lo que costaría recorrer `graph.nodes`.
    ya_vistos = {c.pk for c in candidates if getattr(c, "pk", None) is not None}
    for edge in graph.edges.filter(target_port="broker").select_related("target_node").order_by("pk"):
        if edge.target_node_id in ya_vistos:
            continue
        ya_vistos.add(edge.target_node_id)
        candidates.append(edge.target_node)

    for candidate in candidates:
        subnode = connected_broker_subnode(candidate)
        if subnode is None:
            # Sin sub-nodo propio no se decide nada acá: dejar que
            # `resolve_broker_account_for_on_candle` caiga en
            # `graph.data_broker_account` desde ESTE candidato haría ganar al
            # fallback de grafo entero por delante del sub-nodo explícito de
            # otro candidato. El fallback va abajo, una sola vez.
            continue
        if subnode.type_id == "paperbroker":
            # Cableado a propósito al simulador. Si es EL nodo que colocó la
            # orden, se corta acá: no es que "no se encontró" broker real, es
            # que ese nodo no colocó nada en ningún exchange, y seguir
            # buscando acabaría preguntándole a otra cuenta por una orden que
            # nunca existió allí. Si es solo otro On Candle del grafo, no dice
            # nada sobre los demás -- se sigue mirando.
            if candidate is node:
                return None
            continue
        account = resolve_broker_account_for_on_candle(candidate, graph)
        if account is not None and account.broker_id != "PAPER":
            return account

    fallback = graph.data_broker_account
    if fallback is not None and fallback.broker_id != "PAPER":
        return fallback
    return None


def real_broker_for_graph(graph: WorkflowGraph, node=None):
    """El broker REAL instanciado de este grafo, o `None`. Ver
    `real_broker_account_for_graph` para la escalera de resolución."""
    from marketdata.services import instantiate_broker

    account = real_broker_account_for_graph(graph, node)
    return instantiate_broker(account) if account is not None else None


def _reconcile_order(run, broker, order: Order, errors: list[str] | None = None) -> str | None:
    """Pregunta por UNA orden y, si cambió, dispara el manejo del fill.

    Devuelve una etiqueta de lo que pasó (para el log del llamador) o `None`
    si sigue viva.

    `errors`, si se pasa, recibe una línea por consulta que no se pudo hacer.
    El worker en vivo no lo usa (se reintenta solo cada pasada), pero el
    re-sync manual sí: sin eso, un fallo de la API se le presentaba al usuario
    como "el broker dice lo mismo que la base de datos"."""
    market = trade_market(order.trade)
    try:
        status = broker.get_order_status(order.symbol, order.exchange_order_id, market)
    except Exception as exc:
        # Una consulta fallida NO es un fill. Se registra y se vuelve a
        # intentar en la siguiente pasada: dar por llenada una orden por un
        # error de red colocaría un TP/SL contra una posición que no existe.
        logger.exception(
            "No se pudo consultar el estado de la orden %s (%s) -- se reintentará.",
            order.exchange_order_id, order.symbol,
        )
        if errors is not None:
            errors.append(f"{order.symbol} {order.role} {order.exchange_order_id}: {exc}")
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

    broker = real_broker_for_graph(graph)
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


def _reverify_active_entry(broker, trade: Trade, errors: list[str] | None = None) -> str | None:
    """¿La entrada de este trade ACTIVE llenó DE VERDAD?

    `_reconcile_order` solo mira órdenes en `_LIVE_STATUSES`, así que una
    entrada marcada FILLED por error queda fuera de su alcance para siempre.
    Y marcarlas por error pasó: `BitunixBroker.get_order_status` daba por
    llenada, en futuros, cualquier orden ausente de la lista de PENDIENTES --
    incluidas las que el usuario había cancelado a mano en la app. El
    resultado eran tres cortos de LTCUSDT en ACTIVE ("posición abierta") que
    en el exchange constaban como canceladas y nunca se ejecutaron.

    Se le vuelve a preguntar al exchange por esa entrada. Si contesta
    CANCELED, se revierte el fill fantasma (`position_manager.
    revert_phantom_entry_fill`). Si contesta FILLED -- el caso normal, y el de
    cualquier trade sano -- no se toca nada; la comprobación cuesta una
    llamada por trade abierto y es la única forma de que un estado falso ya
    escrito pueda repararse.

    Devuelve la línea de novedad, o `None` si no había nada que corregir."""
    if trade.status != TradeStatus.ACTIVE:
        return None
    entry = trade.entry_order
    if entry is None or not entry.exchange_order_id:
        return None
    if entry.status != OrderStatusChoices.FILLED:
        return None

    try:
        estado = broker.get_order_status(entry.symbol, entry.exchange_order_id, trade_market(trade))
    except Exception as exc:
        # Una consulta fallida no revierte nada, por el mismo motivo que en
        # `_reconcile_order`: un error de red no es una cancelación.
        logger.exception(
            "resync: no se pudo re-verificar la entrada %s (%s) del trade %s -- se reintentará.",
            entry.exchange_order_id, entry.symbol, trade.pk,
        )
        if errors is not None:
            errors.append(f"{entry.symbol} entrada {entry.exchange_order_id}: {exc}")
        return None

    if estado != OrderStatus.CANCELED:
        return None

    position_manager.revert_phantom_entry_fill(broker, trade)
    return (
        f"entrada {entry.exchange_order_id} constaba LLENADA en la base de datos pero el exchange la da por "
        f"CANCELADA -- nunca hubo posición; el trade pasa a cancelado"
    )


def resync_strategy(strategy) -> dict:
    """Reconciliación BAJO DEMANDA de UNA estrategia -- lo que dispara el
    botón "Re-sync broker" del tab Operations.

    Se diferencia de `poll_graph` en tres cosas, y las tres importan:

    · No exige que el grafo esté LIVE. El caso que motiva este botón es
      justamente el contrario: el usuario probó contra el broker desde el
      builder ("Execute up to" con el interruptor de broker real), canceló las
      órdenes a mano en el exchange, y la BD se quedó con el último estado que
      vio -- NEW. Sin worker en vivo corriendo, nadie iba a enterarse nunca.
    · No mira solo `graph.active_run`, sino TODOS los `WorkflowRun` de la
      estrategia que no sean backtest. Cada `Trade` se reconcilia contra su
      propio run, que es el que `handle_execution_report` necesita.
    · Resuelve el broker por el nodo que colocó cada orden
      (`Trade.entry_node`), no solo por el On Candle -- ver
      `real_broker_account_for_graph`.

    ⚠ No es una consulta de solo lectura. Reutiliza `_reconcile_order`, así
    que una entrada que resulte LLENADA pasa por `handle_execution_report` y
    eso COLOCA el TP y el SL reales en el exchange, igual que haría el worker
    en vivo. Es deliberado: dejar en la BD una posición abierta y desprotegida
    porque nadie estaba mirando es peor que colocar las salidas tarde.

    Devuelve `{"changes": [...], "errors": [...], "checked": N}`:

    · `changes` -- una línea por cambio real, con símbolo, orden y qué pasó.
    · `errors` -- una línea por consulta que NO se pudo hacer, con el motivo
      tal cual lo dio el broker. Existe porque "pregunté y no había cambios"
      y "no pude preguntar" son cosas distintas que se veían idénticas: con la
      IP del servidor fuera de la whitelist de Bitunix (`code=10004 Invalid
      IP`) TODAS las consultas fallan, `_reconcile_order` se las traga (bien:
      un error de red no es un fill) y el usuario recibía un "el broker dice
      lo mismo que la BD" que era mentira.
    · `checked` -- cuántas órdenes se llegaron a consultar, para poder decir
      "no había ninguna orden viva que consultar" y no un falso "todo al día".

    Nada de esto lleva un "listo" ni un "ok": si el resultado no dice qué
    orden, de qué símbolo y en qué estado, no sirve para decidir nada."""
    novedades: list[str] = []
    errores: list[str] = []
    consultadas = 0

    graph = getattr(strategy, "workflow_graph", None)
    if graph is None:
        return {"changes": novedades, "errors": errores, "checked": consultadas}

    trades = list(
        Trade.objects.filter(strategy=strategy, status__in=_OPEN_TRADE_STATUSES)
        .exclude(workflow_run__run_mode=WorkflowRunMode.BACKTEST)
        .select_related("workflow_run", "entry_node")
        .prefetch_related("orders")
        .order_by("-created_at")
    )
    # Mismo filtro de seguridad que `poll_graph`: solo se le pregunta al
    # exchange por lo que SALIÓ al exchange. `!= "real"` y no `== "paper"` a
    # propósito -- un Trade anterior a la marca `venue` no la tiene, y para
    # ésos lo seguro es no mandarlos.
    trades = [t for t in trades if (t.metadata or {}).get("venue") == "real"]
    if not trades:
        return {"changes": novedades, "errors": errores, "checked": consultadas}

    # Un broker por nodo de entrada, no por trade: instanciarlo abre un
    # cliente HTTP contra el exchange y varios trades del mismo nodo comparten
    # exactamente la misma cuenta.
    brokers: dict[int | None, object] = {}
    for trade in trades:
        key = trade.entry_node_id
        if key not in brokers:
            try:
                brokers[key] = real_broker_for_graph(graph, trade.entry_node)
            except Exception as exc:
                logger.exception(
                    "resync: no se pudo instanciar el broker del nodo %s (estrategia %s).",
                    key, strategy.pk,
                )
                errores.append(f"no se pudo abrir la conexión con el broker: {exc}")
                brokers[key] = None
        broker = brokers[key]
        if broker is None:
            continue

        # Antes de mirar las órdenes vivas: ¿la entrada de un trade ACTIVE
        # llenó DE VERDAD? Ver `_reverify_active_entry`.
        consultadas += 1
        try:
            novedad = _reverify_active_entry(broker, trade, errores)
        except Exception as exc:
            logger.exception("resync: fallo re-verificando la entrada del trade %s.", trade.pk)
            errores.append(f"{trade.symbol} trade {trade.pk}: {exc}")
            novedad = None
        if novedad:
            novedades.append(f"{trade.symbol}: {novedad}")
            continue

        for order in sorted(trade.orders.all(), key=lambda o: (0 if o.role == OrderRole.ENTRY else 1, o.pk)):
            if order.status not in _LIVE_STATUSES or not order.exchange_order_id:
                continue
            # Igual que en `poll_graph`: la iteración anterior pudo cerrar el
            # trade (el TP llenó y se canceló el SL), y preguntar por una
            # orden que acabamos de cancelar nosotros solo gasta una llamada.
            trade.refresh_from_db()
            if trade.status not in _OPEN_TRADE_STATUSES:
                break
            order.refresh_from_db()
            if order.status not in _LIVE_STATUSES:
                continue
            consultadas += 1
            try:
                novedad = _reconcile_order(trade.workflow_run, broker, order, errores)
            except Exception as exc:
                logger.exception(
                    "resync: fallo reconciliando la orden %s (%s) del trade %s.",
                    order.exchange_order_id, order.symbol, trade.pk,
                )
                errores.append(f"{order.symbol} {order.role} {order.exchange_order_id}: {exc}")
                continue
            if novedad:
                novedades.append(f"{trade.symbol}: {novedad}")

    return {"changes": novedades, "errors": errores, "checked": consultadas}
