import logging

from app.core.models.orders import OrderRequest, OrderType
from app.core.models.signals import Side
from app.core.sizing import calc_quantity
from workflows.execution import position_manager
from workflows.execution.base import NodeExecutor
from workflows.execution.context_ns import internal_ns
from workflows.execution.nodes._shared import (
    _upstream_triggered,
    gate_triggered,
    incoming_edges,
    latest_record,
    outgoing_edges,
    resolve_capital,
    resolve_order_percent,
    resolve_order_side,
    resolve_symbol,
    resolve_trade_side,
    upstream_output_by_type,
)
from workflows.execution.exit_levels import normalize_kind, resolve_exit_level, resolve_exit_pair
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.operations_snapshot import (
    _pair_entries_with_ocos,
    _serialize_open_position,
    _serialize_pending_order,
)
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult

logger = logging.getLogger(__name__)

# calc_quantity exige 0 < percent < 1 estricto — 0.99 es la aproximación a
# "toda la posición".
FULL_POSITION_PERCENT = 0.99

# Tipos de nodo cuyo output puede aportar estructura (top/bottom de Order
# Block, high/low del último swing, atr) a la fórmula real de SL dinámico.
_OB_TYPES = ("bullish-ob", "bearish-ob")
_SWING_HIGH_TYPES = ("swing-high",)
_SWING_LOW_TYPES = ("swing-low",)
_ATR_TYPES = ("atr",)
_BB50_TYPES = ("bollinger-bands",)


def _capture_structure_refs(node, state: ExecutionState, is_buy: bool) -> dict:
    """Los números de estructura que hay corriente arriba de ESTE nodo, ahora.

    Se leen durante la pasada porque es el único momento en que se pueden
    leer: el nodo tiene los cables al Order Block / swing / ATR / Bollinger,
    y `execution_report_bridge` -- que corre en el instante del fill, fuera
    del grafo y quizá muchas velas después -- no tiene ninguno. Así que la
    pasada captura los valores y el fill los combina con el precio real de
    entrada (ver `workflows/execution/exit_levels.py`).

    Solo se guarda lo que de verdad esté conectado: las claves ausentes son
    la señal de "esta variante no se puede calcular, cae al porcentaje"."""
    refs: dict[str, float] = {}

    ob = latest_record(upstream_output_by_type(node, state, _OB_TYPES))
    if ob:
        if ob.get("top") is not None:
            refs["ob_top"] = float(ob["top"])
        if ob.get("bottom") is not None:
            refs["ob_bottom"] = float(ob["bottom"])

    swing_types = _SWING_LOW_TYPES if is_buy else _SWING_HIGH_TYPES
    swing = latest_record(upstream_output_by_type(node, state, swing_types))
    if swing:
        if is_buy and swing.get("low") is not None:
            refs["swing_low"] = float(swing["low"])
        if not is_buy and swing.get("high") is not None:
            refs["swing_high"] = float(swing["high"])

    atr_snapshot = upstream_output_by_type(node, state, _ATR_TYPES)
    if atr_snapshot and atr_snapshot.get("atr") is not None:
        refs["atr"] = float(atr_snapshot["atr"])

    bb50 = upstream_output_by_type(node, state, _BB50_TYPES)
    if bb50 and bb50.get("middle") is not None:
        refs["bb50_middle"] = float(bb50["middle"])

    return refs


_ORDER_NODE_TYPES = ("limit-order", "market-order")


def _upstream_order_side(node, state: ExecutionState) -> str | None:
    """El lado ("BUY"/"SELL") de la orden a la que protege este TP/SL, leído
    de la orden que REALMENTE se colocó en esta pasada.

    Existe porque `resolve_trade_side(state)` responde a nivel de PASADA, no
    de rama: sin ningún `entry-condition` en el grafo cae a `strategy.side`,
    que es estático. En un grafo con dos ramas mutuamente excluyentes armadas
    con nodos `if` -- el patrón normal -- eso significa que el TP/SL de la
    rama CORTA se calculaba como si fuera larga: con la estrategia en BUY y
    una entrada SELL a 45.30, el take-profit salía a 45.53 (POR ENCIMA de la
    entrada, o sea en pérdida) y el stop-loss a 44.85 (por debajo, donde
    debería estar el objetivo). Los dos exactamente al revés. Ver
    `docs/plans/bugs.md`.

    Se recorren las aristas de ENTRADA en anchura porque el cableado normal
    encadena `limit-order -> take-profit -> stop-loss`: el stop-loss llega a
    su orden a dos saltos, pasando por el take-profit.

    `None` = no hay ningún nodo de orden corriente arriba (un TP/SL suelto,
    o colgado de algo que no es una orden); quien llama decide el fallback."""
    seen = set()
    frontier = [node]
    while frontier:
        current = frontier.pop(0)
        for edge in incoming_edges(current, state):
            source = edge.source_node
            if source.pk in seen:
                continue
            seen.add(source.pk)
            if source.type_id in _ORDER_NODE_TYPES:
                result = state.node_outputs.get(source.pk)
                # Solo sirve una orden que de verdad se colocó en ESTA pasada:
                # su `output` es el dict con el `side` resuelto. Una rama
                # podada por un `if` deja `output=None` y no dice nada del
                # lado -- se sigue buscando por si hay otra orden conectada.
                if result is not None and isinstance(result.output, dict):
                    side = result.output.get("side")
                    if side:
                        return str(side).upper()
            frontier.append(source)
    return None


def _build_exit_plan(node, state: ExecutionState, direction: int, cfg: dict | None = None,
                     is_buy: bool | None = None) -> dict:
    """La RECETA de un TP/SL, no su precio. `direction=-1` stop-loss,
    `+1` take-profit.

    Antes esta función se llamaba `_compute_exit_level` y devolvía un precio
    calculado sobre `state.tick.close` -- el cierre de la vela que estaba
    corriendo. Con una entrada a mercado daba igual (entrada ≈ cierre), pero
    con un `limit-order` dejado en un Order Block al que el precio llega dos
    velas después, el TP/SL quedaban anclados a una vela que no tiene nada
    que ver con el precio al que se entró: un stop-loss de un largo podía
    acabar POR ENCIMA de la entrada. `exit_levels.py` documenta el caso real
    con números.

    Ahora se guarda qué hay que calcular y con qué referencias, y el precio
    sale en `execution_report_bridge` cuando el broker informa el fill.

    `cfg` opcional -- por defecto `node.config`. El parámetro existe para que
    un llamador pueda construir el plan a partir de otro sub-config (lo usaba
    el desaparecido `tranche-entry` con sus `sl_type`/`sl_value`); se conserva
    porque no cuesta nada y mantiene la función utilizable desde fuera del
    nodo.

    `preview` es SOLO para enseñar: el nivel que saldría si la entrada
    llenara al cierre de esta misma vela. Nada lo usa para colocar."""
    cfg = cfg if cfg is not None else node.config
    # El lado de la ORDEN que este TP/SL protege manda sobre el lado de la
    # pasada: en un grafo con ramas long/short hechas con `if`, `resolve_
    # trade_side` devuelve el mismo valor para las dos (ver
    # `_upstream_order_side`), y el TP/SL de la rama corta salía invertido.
    # `is_buy` explícito: lo pasa `_attached_exit_levels`, que construye estos
    # planes DESDE el nodo de orden y por tanto antes de que esa orden haya
    # guardado su `output` -- ahí `_upstream_order_side` no encontraría nada y
    # caería al lado estático de la estrategia, que es justo el bug.
    if is_buy is None:
        order_side = _upstream_order_side(node, state)
        is_buy = (order_side or resolve_trade_side(state)) == Side.BUY.value
    kind = normalize_kind(cfg.get("type"))
    default_value = 2 if direction == -1 else 4
    plan = {
        "kind": kind,
        "value": float(cfg.get("value", default_value) or default_value),
        "atr_mult": float(cfg.get("atrMultiplier", 0.5) or 0.5),
        "refs": _capture_structure_refs(node, state, is_buy),
    }
    # El preview usa el cierre actual como si fuera el precio de entrada --
    # es exactamente lo que el nodo hacía ANTES para todo, aquí degradado a
    # lo único para lo que servía: que el log diga un número.
    plan["preview"] = resolve_exit_level(
        plan, direction=direction, is_buy=is_buy, fill_price=float(state.tick.close)
    )
    return plan


def _downstream_exit_nodes(node, state: ExecutionState):
    """Los nodos `stop-loss`/`take-profit` colgados de ESTE nodo de orden.

    Se recorren las aristas salientes en anchura (un TP/SL puede estar a más
    de un salto: `limit-order -> take-profit -> stop-loss` es un cableado
    normal). Devuelve `(nodo_sl, nodo_tp)`, cualquiera de los dos `None`."""
    sl_node = tp_node = None
    seen = set()
    frontier = [node]
    while frontier:
        current = frontier.pop(0)
        for edge in outgoing_edges(current, state):
            target = edge.target_node
            if target.pk in seen:
                continue
            seen.add(target.pk)
            if target.type_id == "stop-loss" and sl_node is None:
                sl_node = target
            elif target.type_id == "take-profit" and tp_node is None:
                tp_node = target
            frontier.append(target)
    return sl_node, tp_node


def _attached_exit_levels(node, state: ExecutionState, entry_price: float, is_buy: bool):
    """`(sl_price, tp_price)` para adjuntar a la orden de entrada, o
    `(None, None)` si el grafo no tiene TP/SL colgados de este nodo.

    Se pueden calcular ACÁ, antes de que los nodos `stop-loss`/`take-profit`
    corran, porque `_build_exit_plan` es una función pura de `(nodo, state)`:
    lee `node.config` y captura las referencias de estructura de las aristas
    de ENTRADA de ese nodo, que en el orden topológico ya se ejecutaron. No
    hace falta reordenar el motor ni diferir la colocación.

    El nivel se ancla a `entry_price` -- el precio límite de la entrada, que
    es el precio al que ESTA orden va a llenar -- y no al cierre de la vela.
    Es exactamente la corrección que documenta `exit_levels.py`, aplicada un
    paso antes: acá el fill todavía no ocurrió, pero para una LIMIT su precio
    ya lo conocemos."""
    sl_node, tp_node = _downstream_exit_nodes(node, state)
    if sl_node is None and tp_node is None:
        return None, None
    sl_plan = _build_exit_plan(sl_node, state, direction=-1, is_buy=is_buy) if sl_node is not None else None
    tp_plan = _build_exit_plan(tp_node, state, direction=1, is_buy=is_buy) if tp_node is not None else None
    return resolve_exit_pair(sl_plan, tp_plan, is_buy=is_buy, fill_price=entry_price)


#-- Brokers que hablan con un exchange DE VERDAD. La lista es explícita (y no
#-- "todo lo que no sea PaperBroker") a propósito: esta marca decide si el
#-- `order_tracker` le va a preguntar al exchange por una orden, así que lo
#-- desconocido tiene que caer del lado seguro. Un broker nuevo que no se
#-- agregue acá se tratará como simulado -- no operará de menos, solo no se
#-- reconciliará, que es el fallo barato de los dos.
_REAL_BROKER_TYPES = ("BitunixBroker", "BinanceBroker", "MT5Broker")


def _venue_of(broker) -> str:
    """`"real"` si esta orden sale al exchange, `"paper"` si la recibe el
    simulador. Se decide por el TIPO del broker que `_execution_broker`
    devolvió -- la única fuente fiable, porque el `exchange_order_id` de los
    dos mundos es indistinguible a simple vista (el del PaperBroker es un
    contador que arranca en 1). Ver `create_pending_trade`."""
    return "real" if type(broker).__name__ in _REAL_BROKER_TYPES else "paper"


#-- Brokers cuyo `place_order` sabe dejar la posición protegida en el mismo
#-- acto de abrirla, leyendo `OrderRequest.tp_price`/`sl_price`. CÓMO lo hagan
#-- es asunto suyo y no es igual en los dos: Bitunix los manda dentro del
#-- cuerpo de la entrada (`tpPrice`/`slPrice`), y Binance -- que no admite
#-- adjuntarlos -- coloca acto seguido un `TAKE_PROFIT_MARKET` y un
#-- `STOP_MARKET` con `closePosition`. Para el motor los dos son lo mismo:
#-- "esta orden ya sale protegida, no le cuelgues nada al llenar".
_ATTACHED_EXIT_BROKERS = ("BitunixBroker", "BinanceBroker")


def _supports_attached_exits(broker, market: str) -> bool:
    """¿Este destino deja la posición protegida al colocar la entrada?

    Solo en futuros. El PaperBroker queda fuera a propósito: su flujo de
    OCO/órdenes independientes ya está probado y no hay motivo para tocarlo.
    En spot tampoco -- ahí el OCO nativo sigue siendo el camino."""
    return market == "futures" and type(broker).__name__ in _ATTACHED_EXIT_BROKERS


@register_executor
class MarketOrderExecutor(NodeExecutor):
    """Orden a mercado.

    `side`: "buy"/"sell" lo fija en el nodo; "auto" (por defecto) lo deduce
    del `entry-condition` que haya disparado y, si no hay ninguno, del
    `Strategy.side` estático -- ver `resolve_order_side`.

    `size_pct`: qué porcentaje del capital compromete (99 por defecto, que
    era el valor hardcodeado de antes).

    `symbol`: sobre qué par se coloca. Vacío = el de la estrategia, ver
    `resolve_symbol`."""

    type_key = "market-order"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=None)

        symbol = resolve_symbol(node, state)
        side = resolve_order_side(node, state)
        price = float(state.tick.close)
        quantity = _sized_quantity(node, state, price, symbol)
        if quantity is None:
            return NodeExecutionResult(output=None)
        # PaperBroker.place_order() siempre crea una orden LIMIT internamente
        # (ver app/brokers/paper.py) — hay que pasar price explícito o
        # _filled() rompe con order.price=None.
        broker, market = _execution_broker(node, state)
        sl_price = tp_price = None
        if _supports_attached_exits(broker, market):
            sl_price, tp_price = _attached_exit_levels(
                node, state, entry_price=price, is_buy=side == Side.BUY.value)
        order = OrderRequest(
            symbol=symbol, side=Side(side), quantity=quantity,
            order_type=OrderType.MARKET, price=price, market=market,
            tp_price=tp_price, sl_price=sl_price,
        )
        ack, _ = broker.place_order(order)
        _record_entry(node, state, symbol=symbol, side=side, quantity=quantity, price=price,
                      order_id=ack.exchange_order_id, market=market, order_type="MARKET",
                      tp_price=tp_price, sl_price=sl_price, venue=_venue_of(broker))
        return NodeExecutionResult(output={
            "exchange_order_id": ack.exchange_order_id, "quantity": quantity, "side": side,
            "price": price, "market": market, "symbol": symbol,
            "tp_price": tp_price, "sl_price": sl_price,
        })


def _resolve_price(node, state: ExecutionState) -> float:
    """El `price` del catálogo, resuelto como expresión.

    Antes era `float(node.config.get("price") or state.tick.close)` a secas:
    un número fijo o el cierre de la vela. Eso hacía imposible lo que la
    estrategia realmente pide -- dejar la orden EN el Order Block, no al
    precio de mercado -- porque el nivel del OB solo se conoce en ejecución.

    Ahora el campo pasa por `resolve_node_template`, así que acepta un token
    apuntando a cualquier nodo conectado corriente arriba:

        {{ $node["bull_ob"].json.bottom }}   -> borde inferior del OB
        {{ $node["bull_ob"].json.mid }}      -> mitad del OB
        {{ $node["bull_ob"].json.top }}      -> borde superior

    Vacío -> cierre de la vela, igual que siempre. Un token que no resuelve
    (nodo desconectado, clave inexistente, la lista de OBs vacía) tampoco
    rompe: `resolve_node_template` devuelve el texto original sin tocar, y
    acá se cae al cierre dejando aviso en el log -- colocar la orden al
    precio equivocado sería peor que colocarla al de mercado."""
    raw = node.config.get("price")
    if raw in (None, ""):
        return float(state.tick.close)

    resolved = resolve_node_template(raw, node, state) if isinstance(raw, str) else raw
    try:
        return float(resolved)
    except (TypeError, ValueError):
        logger.warning(
            "limit-order %s: `price` (%r) no resolvió a un número (quedó %r) -- usando el cierre de la vela.",
            node.client_id, raw, resolved,
        )
        return float(state.tick.close)


@register_executor
class LimitOrderExecutor(NodeExecutor):
    """`gate_triggered` y no `_upstream_triggered` (como market-order): desde
    que `price` acepta una expresión, este nodo necesita el Order Block
    cableado a su entrada para poder leerle el nivel, y `_upstream_triggered`
    -- un OR ciego sobre la truthiness de TODOS los upstreams -- habría
    tomado la lista de OBs (no vacía casi siempre) como señal de disparo.
    `gate_triggered` ignora los tipos de referencia de estructura, así que
    solo dispara la señal de verdad. Mismo criterio que stop-loss/take-profit,
    que ya recibían estructura además de su gate.

    `side`: "buy"/"sell" lo fija en el nodo; "auto" (por defecto) lo deduce
    del `entry-condition` que haya disparado y, si no, del `Strategy.side`
    estático -- ver `resolve_order_side`.

    `size_pct`: qué porcentaje del capital compromete (99 por defecto, que
    era el valor hardcodeado de antes).

    `symbol`: sobre qué par se coloca. Vacío = el de la estrategia, ver
    `resolve_symbol`."""

    type_key = "limit-order"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)

        symbol = resolve_symbol(node, state)
        side = resolve_order_side(node, state)
        price = _resolve_price(node, state)
        quantity = _sized_quantity(node, state, price, symbol)
        if quantity is None:
            return NodeExecutionResult(output=None)
        # El broker Y el mercado salen del sub-nodo de conexión, igual que
        # en Balance / Open Orders: si el grafo dice Bitunix futuros, la orden
        # va a Bitunix futuros -- no al simulador.
        broker, market = _execution_broker(node, state)
        sl_price = tp_price = None
        if _supports_attached_exits(broker, market):
            sl_price, tp_price = _attached_exit_levels(
                node, state, entry_price=price, is_buy=side == Side.BUY.value)
        order = OrderRequest(
            symbol=symbol, side=Side(side), quantity=quantity,
            order_type=OrderType.LIMIT, price=price, market=market,
            tp_price=tp_price, sl_price=sl_price,
        )
        ack, _ = broker.place_order(order)
        _record_entry(node, state, symbol=symbol, side=side, quantity=quantity, price=price,
                      order_id=ack.exchange_order_id, market=market, order_type="LIMIT",
                      tp_price=tp_price, sl_price=sl_price, venue=_venue_of(broker))
        return NodeExecutionResult(output={
            "exchange_order_id": ack.exchange_order_id, "quantity": quantity, "side": side,
            "price": price, "market": market, "symbol": symbol,
            "tp_price": tp_price, "sl_price": sl_price,
        })


def _sized_quantity(node, state: ExecutionState, price: float, symbol: str) -> float | None:
    """La cantidad a operar, o `None` si no da para una orden real.

    `calc_quantity` redondea el resultado a 4/3/2 decimales según el precio
    (`app/strategy_conditions.py`), y para un activo caro eso puede dar
    exactamente CERO: al 2% de 100 USD, con el BTC a 63.487, sale
    `round(0.0000315, 4) = 0.0`.

    Antes esa orden se colocaba igual. El `PaperBroker` la aceptaba, la llenaba,
    le disparaba el take-profit y la contaba como operación ganadora -- todo
    con cantidad 0, así que el balance no se movía ni un céntimo. El log del
    usuario tenía cinco entradas y cinco TP seguidos con `qty=0.0000` y
    `balance=1000.00` invariable: un backtest que parecía funcionar y no
    estaba operando nada.

    Devolver `None` y no colocar es lo correcto: una orden de cantidad cero no
    es una orden. Se explica en el log con los tres números que hacen falta
    para arreglarlo (capital, porcentaje y precio)."""
    capital = resolve_capital(state)
    percent = resolve_order_percent(node)
    quantity = calc_quantity(price, capital, percent)
    if quantity > 0:
        return quantity
    logger.warning(
        "%s (%s): la cantidad calculada es 0 y no se coloca nada. Capital %.2f x %.2f%% = %.2f USD, "
        "que al precio %.2f queda por debajo de la precisión mínima. Sube el capital o el tamaño (size_pct).",
        node.client_id, symbol, capital, percent * 100, capital * percent, price,
    )
    return None


def _record_entry(node, state: ExecutionState, *, symbol: str, side: str, quantity: float,
                  price: float, order_id, market: str, order_type: str,
                  tp_price: float | None = None, sl_price: float | None = None,
                  venue: str = "paper") -> None:
    """Registra en la BD la orden de entrada que se acaba de colocar.

    Antes esto solo pasaba con `order_mode="independent"`, y lo llamaban
    stop-loss/take-profit adivinando los datos (`quantity` recalculada con
    `FULL_POSITION_PERCENT`, `entry_price` aproximado con el cierre de la
    vela). Ahora lo llama el NODO QUE COLOCÓ la orden, con los valores
    reales, y en todos los modos. Tres cosas dependen de ello:

    · El tracker de órdenes (`workflows/execution/order_tracker.py`) necesita
      una lista de qué órdenes vigilar en el exchange. Sin fila en la BD, una
      entrada colocada en Bitunix era invisible para el backend en cuanto
      terminaba la pasada.
    · El OCO gestionado por el backend necesita un `Trade` al que colgar el
      TP y el SL como hermanos, para poder cancelar uno cuando el otro llena.
    · `Cancel All Orders` puede reflejar la cancelación en la BD y no solo en
      el exchange.

    Idempotente por `exchange_order_id` (ver `create_pending_trade`), así que
    un re-dispatch de la misma vela no duplica.

    No propaga: que falle el registro en la BD no debe tumbar la pasada
    cuando la orden YA está colocada en el exchange -- el log queda con el
    motivo y el tracker reconciliará por lista de pendientes."""
    if not order_id:
        return
    try:
        position_manager.create_pending_trade(
            state.run, symbol=symbol, side=side, quantity=quantity, entry_price=price,
            entry_client_order_id=str(order_id), entry_exchange_order_id=str(order_id),
            entry_order_type=order_type, node=node, market=market,
            tp_price=tp_price, sl_price=sl_price, venue=venue,
        )
    except Exception:
        logger.exception(
            "No se pudo registrar en la BD la entrada %s (%s %s) -- la orden SÍ está colocada en el broker.",
            order_id, symbol, side,
        )


@register_executor
class StopLossExecutor(NodeExecutor):
    """No coloca nada: guarda el PLAN de la salida en context_data.

    El SL real (el OCO, o la orden independiente) se coloca cuando la orden
    de entrada efectivamente llena -- ver
    `workflows/execution/execution_report_bridge.py` -- y no en este mismo
    pase, para no dejar la salida activa antes de tener posición abierta.

    Lo que cambió: antes se guardaba un PRECIO ya calculado sobre el cierre
    de la vela; ahora se guarda la receta, y el precio se resuelve con el
    `fill_price` real de la entrada. Ver `workflows/execution/exit_levels.py`
    para el caso concreto que esto arregla (un stop-loss de un largo que
    acababa por encima del precio de entrada)."""

    type_key = "stop-loss"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)
        plan = _build_exit_plan(node, state, direction=-1)
        order_mode = node.config.get("order_mode", "oco")
        internal_ns(state.run.context_data)["_pending_stop_loss"] = plan
        internal_ns(state.run.context_data)["_pending_stop_loss_mode"] = order_mode
        return NodeExecutionResult(output=plan)


@register_executor
class TakeProfitExecutor(NodeExecutor):
    """Mismo esquema que StopLossExecutor — guarda el plan, no el precio.

    Con `type="rr"` (Risk/Reward) el nivel depende de la distancia al
    stop-loss, o sea del precio de entrada: es literalmente incalculable
    durante la pasada. Por eso hasta ahora esa opción del catálogo se
    comportaba igual que "percent" sin avisar. Ahora se resuelve en el fill,
    después del stop-loss (ver `exit_levels.resolve_exit_pair`)."""

    type_key = "take-profit"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)
        plan = _build_exit_plan(node, state, direction=1)
        order_mode = node.config.get("order_mode", "oco")
        internal_ns(state.run.context_data)["_pending_take_profit"] = plan
        internal_ns(state.run.context_data)["_pending_take_profit_mode"] = order_mode
        return NodeExecutionResult(output=plan)


@register_executor
class OpenPositionsExecutor(NodeExecutor):
    """Lista de posiciones abiertas (entradas LLENADAS cuyo OCO sigue activo,
    o sin OCO) leída DIRECTO de `state.broker.state` -- misma forma que el
    tab Operations (`operations_snapshot.sync_operations_snapshot`), pero
    válida en el MISMO pase tanto en live como en backtest (a diferencia de
    `sync_operations_snapshot`, que en live solo corre al final del pase y en
    backtest no corre nunca). Sin broker (dispatch manual/on-start) -> lista
    vacía: es la respuesta real ("no hay contexto de posiciones"), y mantener
    el tipo de salida siempre-lista evita sorpresas en nodos que la cuentan/
    indexan (Max Filled Operations, Item at Index).

    **Parámetros**: `symbol` -- vacío = el par de la estrategia (ver
    `resolve_symbol`). Filtrar es lo correcto ahora que los nodos de orden
    pueden operar un par distinto al de la estrategia: sin filtro, un
    "¿tengo posición abierta?" en BTCUSDT respondería que sí por una
    posición en ETHUSDT que abrió otra rama del grafo."""

    type_key = "open-positions"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if state.broker is None:
            return NodeExecutionResult(output=[])
        symbol = resolve_symbol(node, state)
        positions = []
        for entry, oco in _pair_entries_with_ocos(state.broker.state):
            if oco is not None and not oco.active:
                continue  # cerrada -> no es posición abierta
            if entry.symbol.upper() != symbol.upper():
                continue
            positions.append(_serialize_open_position(entry, oco))
        return NodeExecutionResult(output=positions)


def _account_context(node, state: ExecutionState):
    """`(etiqueta, market, broker)` de la cuenta que le toca a ESTE nodo.

    Lo comparten Balance, Open Orders y Cancel Orders: los tres necesitan
    exactamente lo mismo -- de qué cuenta hablamos, si es spot o futuros, y
    un `Broker` con el que preguntar.

    Escalera de resolución, de lo más específico a lo más general:

    1. El sub-nodo Broker enchufado al slot `broker` de este mismo nodo.
    2. Si no hay, el sub-nodo Broker del On Candle del grafo. Este es el caso
       normal en draft: evita tener que tirar un segundo cable desde el mismo
       nodo Bitunix hasta cada nodo de cuenta. Mismo fallback que
       `compile.py::_get_candles_account` usa para los `get-candles`.
    3. Sin sub-nodo real (o con un `paperbroker`), el PaperBroker de la
       corrida. Es lo que mantiene estos nodos utilizables en backtest.

    Spot o futuros NO es un parámetro de estos nodos: sale del `market` del
    sub-nodo de conexión, que es donde vive el resto de la identidad de la
    cuenta. Cambiar el selector en el nodo Bitunix cambia lo que devuelven
    todos ellos a la vez, sin tocarlos.

    El tercer elemento devuelto es `None` cuando no hay broker alguno (una
    pasada sin contexto de ejecución); quien llama decide si eso es vacío o
    error.

    Los imports van adentro y no arriba porque `live_manager` importa
    `dispatch` -> `engine` -> este mismo paquete `nodes`: a nivel de módulo
    el ciclo revienta en cuanto algo importa `live_manager` primero (el
    gestor de feeds en vivo lo hace al arrancar). Mismo patrón que
    `_shared.py::resolve_df` con `get_history`.

    Cacheada en `state.account_context_cache` por `node.pk` cuando el caller
    lo provee (hoy solo `PaperBacktestRunner`) -- esta resolución no cambia
    entre velas de la misma corrida (depende solo del cableado del grafo y de
    `allow_real_broker`, ambos estáticos durante un run), así que recalcularla
    en cada vela era puro desperdicio de round-trips remotos. Ver
    `ExecutionState.account_context_cache`.
    """
    cache = state.account_context_cache
    if cache is not None and node.pk in cache:
        return cache[node.pk]

    from marketdata.services import instantiate_broker
    from workflows.execution.live_manager import (
        connected_broker_subnode,
        resolve_broker_account_for_on_candle,
    )

    # Se resuelve el SUB-NODO (no solo la cuenta) porque de él sale el
    # `market`. El grafo se toca lo más tarde posible: con un sub-nodo propio
    # ya cableado no hace falta ir a buscar el trigger.
    subnode = connected_broker_subnode(node, state)
    owner = node
    if subnode is None:
        for trigger in state.run.graph.nodes.filter(type_id="on-candle"):
            # Sin `state` acá a propósito -- `trigger` es OTRO nodo del
            # grafo, no necesariamente cubierto por el índice de esta pasada
            # (`state.edges_by_target` solo indexa el sub-grafo alcanzable
            # desde el trigger de ESTA pasada). Ver el docstring de
            # `connected_broker_subnode`.
            subnode = connected_broker_subnode(trigger)
            if subnode is not None:
                owner = trigger
                break

    market = (subnode.config.get("market") if subnode is not None else None) or "spot"

    if subnode is None or subnode.type_id == "paperbroker":
        result = ("paper", market, state.broker)
    # El interruptor "Use real broker" manda por encima del cableado: un
    # borrador que se está armando NO habla con el exchange aunque tenga la
    # cuenta enchufada. Se enciende a mano en el modal de Execute, y siempre
    # en un despliegue en vivo (`dispatch.py`). Sin él, todo -- saldos,
    # órdenes vivas, cancelaciones y colocaciones -- va al simulador.
    elif not state.allow_real_broker:
        result = ("paper", market, state.broker)
    else:
        account = resolve_broker_account_for_on_candle(owner, state.run.graph)
        if account is None:
            result = ("paper", market, state.broker)
        else:
            # Sin try/except a propósito: si las credenciales están mal, la IP
            # no está en la whitelist o el broker no responde, se propaga y el
            # motor marca el nodo FAILED con el motivo real visible en el tab
            # Logs. Con una lista vacía en silencio, la causa más común de
            # fallo (credenciales) sería indistinguible de "la cuenta está
            # limpia" -- justo la conclusión equivocada. Si en un grafo
            # concreto interesa que esto no corte la pasada, para eso está el
            # `On Error = Continue` del nodo.
            result = (f"{account.broker_id}:{account.name} ({market})", market, instantiate_broker(account))

    if cache is not None:
        cache[node.pk] = result
    return result


def _execution_broker(node, state: ExecutionState):
    """`(broker, market)` que RECIBE la orden.

    Hasta ahora los nodos de orden colocaban siempre contra `state.broker`,
    que es el PaperBroker que crean `node_execution.py` / `dispatch.py` /
    el runner de backtest. Daba igual lo que dijera el sub-nodo Broker: la
    orden nunca salía de la máquina. El síntoma era un
    `exchange_order_id: "1"` -- el contador del simulador -- en un log que
    por lo demás parecía correcto.

    Ahora la orden va al mismo sitio del que Balance y Open Orders leen: si
    hay un sub-nodo Bitunix/Binance real, al exchange; si hay un
    `paperbroker` o no hay ninguno, al simulador.

    ⚠ EXCEPCIÓN INNEGOCIABLE: un backtest jamás coloca en el exchange, por
    mucho que su grafo tenga una cuenta real cableada (la tiene: es de donde
    saca las velas). Sin esta guarda, correr un backtest sobre el grafo de
    producción dispararía órdenes reales por cada vela del histórico.
    """
    from workflows.models import WorkflowRunMode

    if state.run.run_mode == WorkflowRunMode.BACKTEST:
        return state.broker, "spot"

    _source, market, broker = _account_context(node, state)
    return (broker if broker is not None else state.broker), market


@register_executor
class BalanceExecutor(NodeExecutor):
    """Saldos de la cuenta, como lista de `{asset, amount, source}`.

    `AccountDataProvider.get_balance()` devuelve `dict[str, float]` en todos
    los brokers, pero con matices por proveedor que conviene tener presentes:
    Bitunix informa el saldo DISPONIBLE (`available`), Binance la suma de
    libre + bloqueado. Por eso la clave se llama `amount` y no `free`: es lo
    único que las dos implementaciones garantizan.

    Params:
      `asset` -- filtra a un solo activo (ej. "USDT"). Vacío = todos.
      `include_zero` -- por defecto se ocultan los saldos en cero; una cuenta
        de Bitunix lista sus 24 monedas y una de Binance cientos, casi todas
        vacías, y ahogan la salida.

    Con `asset` puesto SIEMPRE se emite su registro, aunque el saldo sea 0 y
    aunque el broker ni siquiera lo mencione. Es lo que hace que el nodo se
    pueda usar dentro de una condición: `{{ $node["bal"].json.amount }}`
    resuelve el ÚLTIMO registro de la lista, así que con el filtro puesto hay
    exactamente uno y el token siempre da un número. Si el registro pudiera
    desaparecer, un IF con `amount > 100` no daría False -- daría un error de
    comparación entre el texto del token sin resolver y un número, que el
    motor traga como False sin decir por qué.

    Orden descendente por cantidad: lo que más pesa, primero.
    """

    type_key = "balance"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        source, market, broker = _account_context(node, state)
        raw = broker.get_balance(market) if broker is not None else {}
        raw = {str(asset): float(amount) for asset, amount in (raw or {}).items()}

        asset_filter = str(node.config.get("asset") or "").strip().upper()
        if asset_filter:
            amount = next((v for k, v in raw.items() if k.upper() == asset_filter), 0.0)
            return NodeExecutionResult(output=[{"asset": asset_filter, "amount": amount, "source": source}])

        include_zero = bool(node.config.get("include_zero", False))
        balances = [
            {"asset": asset, "amount": amount, "source": source}
            for asset, amount in raw.items()
            if amount != 0 or include_zero
        ]
        balances.sort(key=lambda row: row["amount"], reverse=True)
        return NodeExecutionResult(output=balances)


def _paper_pending_orders(broker, symbol: str | None) -> list[dict]:
    """Pendientes del PaperBroker -- mismo filtro que
    `sync_operations_snapshot.pending_orders`, leído directo de
    `broker.state` por la misma razón de frescura que OpenPositionsExecutor
    (`sync_operations_snapshot` en vivo solo corre al final del pase, y en
    backtest no corre nunca). Las piernas de un OCO se excluyen: el TP y el
    SL de una posición ya abierta no son órdenes de entrada esperando."""
    return [
        _serialize_pending_order(o)
        for o in broker.state.pending_orders
        if not o.is_oco_leg and (symbol is None or o.symbol.upper() == symbol)
    ]


@register_executor
class OpenOrdersExecutor(NodeExecutor):
    """Órdenes pendientes: colocadas y todavía sin llenar.

    De DÓNDE se leen depende de con qué esté cableado el grafo, no de un
    parámetro: con un sub-nodo Bitunix/Binance real se preguntan al exchange
    (spot o futuros según el `market` de ESE sub-nodo); con un `paperbroker`
    o sin sub-nodo, se leen del broker simulado de la corrida. Así el mismo
    grafo sirve para backtest y para vivo sin tocarlo.

    **Parámetros**: `symbol` -- vacío = el par de la estrategia, ver
    `resolve_symbol`. Nunca queda vacío de verdad, así que el spot de
    Bitunix (cuyo endpoint de pendientes EXIGE símbolo) sigue funcionando
    sin el caso especial que tenía en 0065.
    """

    type_key = "open-orders"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        source, market, broker = _account_context(node, state)
        if broker is None:
            return NodeExecutionResult(output=[])

        symbol = resolve_symbol(node, state)
        if source == "paper":
            return NodeExecutionResult(output=_paper_pending_orders(broker, symbol))

        orders = broker.get_open_orders(market, symbol)
        for order in orders:
            order["source"] = source
        return NodeExecutionResult(output=orders)


@register_executor
class CancelOrdersExecutor(NodeExecutor):
    """Cancela las órdenes pendientes y emite los ids cancelados.

    Es el complemento que le faltaba a Open Orders: una entrada límite dejada
    en un Order Block al que el precio no vuelve se queda pendiente para
    siempre, y con ella bloqueada cualquier guarda del tipo
    "no abrir otra si ya hay una".

    Igual que Open Orders, opera sobre el exchange real o sobre el broker
    simulado según el sub-nodo de conexión del grafo, y hereda de él si es
    spot o futuros.

    **Parámetros**: `symbol` -- vacío = el par de la estrategia, ver
    `resolve_symbol`. Acotar a un par es lo que permite retirar las
    pendientes de la cobertura sin tocar las de la entrada principal cuando
    el grafo opera dos pares.

    Se DISPARA por compuerta (`gate_triggered`), no en cada vela: cancelar es
    una acción, no una consulta. Sin nada truthy en la entrada no hace nada y
    lo dice en su salida, para que se distinga de "no había nada que
    cancelar".

    Cancela en el exchange Y en la base de datos: los `Trade`/`Order` que el
    motor había registrado al colocar la orden pasan a CANCELLED. Sin eso, el
    tracker de órdenes seguiría preguntando por órdenes que ya no existen y
    -- peor -- al no encontrarlas en la lista de pendientes las interpretaría
    como LLENADAS, colocando un TP/SL contra una posición inexistente.
    """

    type_key = "cancel-all-orders"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)

        source, market, broker = _account_context(node, state)
        if broker is None:
            return NodeExecutionResult(output={"cancelled": [], "count": 0, "source": None})

        symbol = resolve_symbol(node, state)
        if source == "paper":
            pendientes = _paper_pending_orders(broker, symbol)
            for order in pendientes:
                broker.cancel_order(order["symbol"], order["order_id"], market)
            cancelled = [str(o["order_id"]) for o in pendientes]
        else:
            cancelled = broker.cancel_open_orders(market, symbol)

        # No propaga: la cancelación en el exchange YA ocurrió, y hacer fallar
        # el nodo por un problema al reflejarlo en la BD daría el mensaje
        # equivocado ("no se canceló") sobre algo que sí se canceló. El
        # tracker reconcilia después.
        try:
            db_cancelled = _mark_db_orders_cancelled(state, symbol)
        except Exception:
            logger.exception(
                "Órdenes canceladas en el broker (%s) pero no se pudo reflejar en la BD.", symbol)
            db_cancelled = None

        return NodeExecutionResult(output={
            "cancelled": cancelled,
            "count": len(cancelled),
            "db_cancelled": db_cancelled,
            "symbol": symbol,
            "market": market,
            "source": source,
        })


def _mark_db_orders_cancelled(state: ExecutionState, symbol: str) -> int:
    """Refleja en la BD las cancelaciones que el exchange acaba de aceptar.

    Se acota a las órdenes de ESTE `WorkflowRun` y a este símbolo, y solo a
    las que seguían marcadas como vivas. No se filtra por los ids que devuelve
    `cancel_open_orders` a propósito: algunos brokers devuelven la lista
    incompleta (o vacía) aunque la cancelación masiva haya funcionado, y dejar
    una fila viva en la BD hace que el tracker la lea después como un fill.
    Marcar todo lo vivo de este par es lo consistente con lo que la llamada
    acaba de hacer en el exchange.

    Un `Trade` cuya ENTRADA se cancela pasa a CANCELLED. Uno cuyo TP/SL se
    cancela NO se toca: la posición sigue abierta (solo se quedó sin
    protección), y decidir qué hacer con ella es del grafo, no de este nodo."""
    from workflows.models.trade import Order, OrderRole, Trade, TradeStatus
    from brokers.models.order import OrderStatusChoices

    vivas = Order.objects.filter(
        trade__workflow_run=state.run,
        symbol__iexact=symbol,
        status__in=(OrderStatusChoices.NEW, OrderStatusChoices.PARTIALLY_FILLED),
    ).select_related("trade")

    afectadas = list(vivas)
    if not afectadas:
        return 0

    Order.objects.filter(pk__in=[o.pk for o in afectadas]).update(status=OrderStatusChoices.CANCELED)
    trade_ids = {o.trade_id for o in afectadas if o.role == OrderRole.ENTRY}
    if trade_ids:
        Trade.objects.filter(pk__in=trade_ids, status=TradeStatus.PENDING).update(status=TradeStatus.CANCELLED)
    return len(afectadas)
