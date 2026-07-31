from __future__ import annotations

import logging
import time

from app.brokers.market_data.live_feed import LiveMarketDataFeed
from app.core.models.market import Candle as FrameworkCandle

from brokers.models import BrokerAccount
from marketdata.services import get_live_feed_for, get_recent_history, upsert_candle
from workflows.execution.dispatch import dispatch_candle
from workflows.execution.nodes._shared import CONCRETE_BROKER_PROVIDER
from workflows.models import WorkflowGraph, WorkflowGraphStatus

logger = logging.getLogger(__name__)

HISTORY_LOOKBACK_CANDLES = 500


def connected_broker_subnode(node, state=None):
    """El nodo sub-nodo (`node_kind="subnode"`) conectado al slot `broker` de
    `node`, si existe. Slot hardcodeado a propósito -- hoy es el único
    `is_subnode_slot` que existe en todo el catálogo (On Candle -> Broker);
    generalizar a "cualquier slot is_subnode_slot" cuando haya un segundo
    caso (ej. un nodo de Conexión a Base de Datos -> sub-nodo Server).
    Público (no `_`-prefijado) -- `node_execution.py` también lo usa
    directamente para distinguir un sub-nodo `paperbroker` (simulación de
    fecha, sin `BrokerAccount` real) de los brokers reales ANTES de decidir
    si vale la pena resolver una cuenta.

    `state` opcional -- SOLO seguro pasarlo cuando `node` es el nodo que la
    pasada actual está ejecutando de verdad (`state.edges_by_target` indexa
    el sub-grafo alcanzable desde EL TRIGGER de esta pasada; un `node`
    ajeno -- ej. buscando el sub-nodo Broker de OTRO trigger del mismo grafo,
    ver `nodes/execution.py::_execution_broker` -- puede no estar cubierto
    por ese índice y `incoming_edges` devolvería `[]` en vez de caer a la
    query real, un falso "sin sub-nodo conectado"). Sin `state` (default),
    comportamiento sin cambios -- query directa, siempre correcta para
    cualquier nodo."""
    if state is not None and state.edges_by_target is not None:
        from workflows.execution.nodes._shared import incoming_edges

        edge = next((e for e in incoming_edges(node, state) if e.target_port == "broker"), None)
    else:
        edge = node.incoming_edges.filter(target_port="broker").select_related("source_node__type").first()
    if edge is None or edge.source_node.type.node_kind != "subnode":
        return None
    return edge.source_node


def resolve_broker_account_for_on_candle(node, graph):
    """Qué `BrokerAccount` usar para abastecer de velas a ESTE nodo On
    Candle específico -- prefiere el broker configurado en su sub-nodo
    Broker conectado (busca la cuenta activa del dueño del grafo para ese
    proveedor) sobre `graph.data_broker_account` (nivel de grafo completo,
    la única fuente que existía antes de que los sub-nodos existieran).
    `None` si no hay ninguna fuente resuelta (ni sub-nodo ni fallback).
    No reconoce `paperbroker` a propósito -- ese sub-nodo no tiene ni
    necesita una `BrokerAccount` real (ver `node_execution.py`, que lo
    intercepta ANTES de llegar acá)."""
    subnode = connected_broker_subnode(node)
    if subnode is not None:
        # Concrete types (binance/kucoin) carry no config -- their identity
        # IS the provider. The legacy generic "broker" node (kept alive for
        # backward compat, see 0018_broker_group_binance_kucoin.py) still
        # resolves via its `config["broker"]` dropdown value.
        provider = CONCRETE_BROKER_PROVIDER.get(subnode.type_id) or subnode.config.get("broker")
        if provider:
            # An explicit `account` (a real BrokerAccount.id, see the
            # concrete types' new "Account" param, 0045_broker_account_param)
            # wins when set -- re-checked against owner/provider/is_active
            # so a stale id (deleted account, account reassigned to a
            # different broker) can't silently leak another user's account
            # or resolve to the wrong provider; falls through to "first
            # active account for this provider" otherwise, same as before
            # this param existed (every graph saved before it defaults to
            # "").
            account_id = subnode.config.get("account")
            if account_id:
                account = BrokerAccount.objects.filter(
                    pk=account_id, owner=graph.strategy.owner, broker_id=provider, is_active=True
                ).first()
                if account is not None:
                    return account
            account = BrokerAccount.objects.filter(
                owner=graph.strategy.owner, broker_id=provider, is_active=True
            ).first()
            if account is not None:
                return account
    return graph.data_broker_account


class LiveFeedManager:
    """
    Mantiene vivas las suscripciones de velas en tiempo real que necesitan
    los `WorkflowGraph` actualmente en `LIVE`, y alimenta `dispatch_candle`
    con cada vela nueva — el disparador que faltaba para que un despliegue
    "en vivo" haga algo de verdad (ver `workflows/execution/dispatch.py`).

    Corre como proceso worker dedicado (`manage.py run_live_market_feeds`),
    no como tarea Celery: una vez abierta, una suscripción de websocket
    (`WebSocketMarketDataFeed`) vive mientras el proceso vive, algo que el
    modelo de tareas cortas de Celery no está pensado para sostener.

    Re-sincroniza periódicamente (`resync_seconds`) qué (broker_account,
    symbol, timeframe) hacen falta — un `WorkflowGraph` puede pasar a LIVE o
    volver a DRAFT/PAUSED en cualquier momento desde el proceso del servidor
    Django (completamente separado de este), así que no basta con calcular
    las suscripciones necesarias una sola vez al arrancar.

    Una sola suscripción por (broker_account, symbol, timeframe) es
    suficiente sin importar cuántos `WorkflowGraph` la comparten:
    `dispatch_candle` ya vuelve a buscar TODOS los grafos LIVE que calzan
    con el símbolo/timeframe de la vela recibida.
    """

    def __init__(self, resync_seconds: float = 15.0):
        self.resync_seconds = resync_seconds
        self._feeds: dict[int, LiveMarketDataFeed] = {}  # BrokerAccount.pk -> feed
        self._subscribed: set[tuple[int, str, str]] = set()  # (broker_account_id, symbol, timeframe)
        self._last_seen: dict[tuple[int, str, str], str] = {}  # key -> last open_time processed
        self._running = False

    def run_forever(self) -> None:
        self._running = True
        logger.info("LiveFeedManager: arrancando (resync cada %ss)", self.resync_seconds)
        while self._running:
            try:
                self._resync()
            except Exception:
                logger.exception("LiveFeedManager: fallo re-sincronizando suscripciones")
            try:
                self._poll_orders()
            except Exception:
                logger.exception("LiveFeedManager: fallo reconciliando órdenes")
            time.sleep(self.resync_seconds)

    def _poll_orders(self) -> None:
        """Pregunta al exchange si alguna de nuestras órdenes vivas cambió.

        Va en el MISMO bucle que las suscripciones de velas, y no en un
        proceso aparte, porque las dos cosas son lo mismo: mantener el estado
        del backend al día con el mundo exterior. Y va DESPUÉS del resync a
        propósito -- un grafo que acaba de pasar a LIVE queda suscrito a sus
        velas antes de que se le reconcilien las órdenes.

        Es la única vía por la que el backend se entera de un fill REAL:
        ningún broker del proyecto tiene stream de datos de usuario enganchado
        (ver `workflows/execution/order_tracker.py`). Import local para no
        cargar el bridge -- y con él el motor entero -- al importar este
        módulo."""
        from workflows.execution.order_tracker import poll_all_live_graphs

        for novedad in poll_all_live_graphs():
            logger.info("OrderTracker: %s", novedad)

    def stop(self) -> None:
        self._running = False
        for feed in self._feeds.values():
            feed.stop()
        self._feeds.clear()
        self._subscribed.clear()
        self._last_seen.clear()

    def _resync(self) -> None:
        needed = self._compute_needed_subscriptions()

        for key in needed - self._subscribed:
            broker_account_id, symbol, timeframe = key
            feed = self._feed_for_account(broker_account_id)
            feed.subscribe(symbol, timeframe, self._make_callback(broker_account_id, symbol, timeframe))
            self._subscribed.add(key)
            logger.info("LiveFeedManager: suscrito a %s/%s (cuenta %s)", symbol, timeframe, broker_account_id)

        for key in self._subscribed - needed:
            broker_account_id, symbol, timeframe = key
            feed = self._feeds.get(broker_account_id)
            if feed is not None:
                feed.unsubscribe(symbol, timeframe)
            self._subscribed.discard(key)
            logger.info("LiveFeedManager: desuscrito de %s/%s (cuenta %s)", symbol, timeframe, broker_account_id)

    def _compute_needed_subscriptions(self) -> set[tuple[int, str, str]]:
        needed: set[tuple[int, str, str]] = set()
        graphs = (
            WorkflowGraph.objects.filter(status=WorkflowGraphStatus.LIVE)
            .select_related("strategy", "data_broker_account")
            .prefetch_related("nodes")
        )
        for graph in graphs:
            symbol = graph.strategy.symbol_id
            for node in graph.nodes.filter(type_id="on-candle"):
                timeframe = str(node.config.get("timeframe", "")).lower()
                if not timeframe:
                    continue
                account = resolve_broker_account_for_on_candle(node, graph)
                if account is not None:
                    needed.add((account.pk, symbol, timeframe))
        return needed

    def _feed_for_account(self, broker_account_id: int) -> LiveMarketDataFeed:
        feed = self._feeds.get(broker_account_id)
        if feed is None:
            account = BrokerAccount.objects.get(pk=broker_account_id)
            feed = get_live_feed_for(account)
            self._feeds[broker_account_id] = feed
        return feed

    def _make_callback(self, broker_account_id: int, symbol: str, timeframe: str):
        def on_new_candle(candle: FrameworkCandle) -> None:
            try:
                self._handle_new_candle(broker_account_id, candle)
            except Exception:
                logger.exception("LiveFeedManager: fallo procesando vela %s/%s", symbol, timeframe)

        return on_new_candle

    def _handle_new_candle(self, broker_account_id: int, candle: FrameworkCandle) -> None:
        print(f"[LIVE_DEBUG] VELA RECIBIDA: {candle.symbol} {candle.timeframe} open={candle.open} high={candle.high} low={candle.low} close={candle.close}")
        key = (broker_account_id, candle.symbol, candle.timeframe)
        open_time = str(candle.open_time)
        if self._last_seen.get(key) == open_time:
            return
        self._last_seen[key] = open_time
        account = BrokerAccount.objects.get(pk=broker_account_id)
        upsert_candle(account, candle)
        df = get_recent_history(
            candle.symbol,
            candle.timeframe,
            upto=candle.close_time or candle.open_time,
            limit=HISTORY_LOOKBACK_CANDLES,
            provider=account.broker_id.lower(),
        )
        if df.empty:
            return
        dispatch_candle(candle, df)
