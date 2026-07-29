import logging

from app.core.models.orders import OrderRequest, OrderType
from app.core.models.signals import Side
from app.strategy_conditions import calc_quantity
from workflows.execution import position_manager
from workflows.execution.base import NodeExecutor
from workflows.execution.context_ns import internal_ns
from workflows.execution.nodes._shared import (
    _upstream_triggered,
    find_entry_order_ids,
    gate_triggered,
    latest_record,
    resolve_order_percent,
    resolve_order_side,
    resolve_symbol,
    resolve_trade_side,
    upstream_output_by_type,
)
from workflows.execution.exit_levels import normalize_kind, resolve_exit_level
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
# "toda la posición" que permite reusarla tal cual cuando NO hay tramos
# (ver TrancheEntryExecutor para el caso con tramos reales).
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


def _build_exit_plan(node, state: ExecutionState, direction: int, cfg: dict | None = None) -> dict:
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

    `cfg` opcional -- por defecto `node.config`, pero `TrancheEntryExecutor`
    pasa su propio sub-config (`sl_type`/`sl_value`/`tp_type`/`tp_value`)
    para construir ambos planes usando el MISMO nodo (necesita las mismas
    conexiones corriente arriba que un stop-loss/take-profit separado,
    evitando además una condición de carrera: si tranche-entry y stop-loss/
    take-profit fueran nodos hermanos independientes, el orden relativo en
    que el motor los ejecuta dentro de la misma pasada no está garantizado).

    `preview` es SOLO para enseñar: el nivel que saldría si la entrada
    llenara al cierre de esta misma vela. Nada lo usa para colocar."""
    cfg = cfg if cfg is not None else node.config
    is_buy = resolve_trade_side(state) == Side.BUY.value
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

        strategy = state.run.graph.strategy
        symbol = resolve_symbol(node, state)
        side = resolve_order_side(node, state)
        price = float(state.tick.close)
        quantity = calc_quantity(price, strategy.capital, resolve_order_percent(node))
        # PaperBroker.place_order() siempre crea una orden LIMIT internamente
        # (ver app/brokers/paper.py) — hay que pasar price explícito o
        # _filled() rompe con order.price=None.
        broker, market = _execution_broker(node, state)
        order = OrderRequest(
            symbol=symbol, side=Side(side), quantity=quantity,
            order_type=OrderType.MARKET, price=price, market=market,
        )
        ack, _ = broker.place_order(order)
        return NodeExecutionResult(output={
            "exchange_order_id": ack.exchange_order_id, "quantity": quantity, "side": side,
            "price": price, "market": market, "symbol": symbol,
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
    solo dispara la señal de verdad. Mismo criterio que stop-loss/take-profit
    /tranche-entry, que ya recibían estructura además de su gate.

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

        strategy = state.run.graph.strategy
        symbol = resolve_symbol(node, state)
        side = resolve_order_side(node, state)
        price = _resolve_price(node, state)
        quantity = calc_quantity(price, strategy.capital, resolve_order_percent(node))
        # El broker Y el mercado salen del sub-nodo de conexión, igual que
        # en Balance / Open Orders: si el grafo dice Bitunix futuros, la orden
        # va a Bitunix futuros -- no al simulador.
        broker, market = _execution_broker(node, state)
        order = OrderRequest(
            symbol=symbol, side=Side(side), quantity=quantity,
            order_type=OrderType.LIMIT, price=price, market=market,
        )
        ack, _ = broker.place_order(order)
        return NodeExecutionResult(output={
            "exchange_order_id": ack.exchange_order_id, "quantity": quantity, "side": side,
            "price": price, "market": market, "symbol": symbol,
        })


def _entry_symbol(state: ExecutionState, entry_order_id: str) -> str:
    """El par de la orden de entrada `entry_order_id`, leído del output del
    nodo que la colocó.

    stop-loss/take-profit NO tienen `symbol` propio a propósito: no eligen
    par, protegen la entrada que ya se colocó -- y desde que market-order/
    limit-order pueden operar un par distinto al de la estrategia, el par de
    esa entrada ya no es necesariamente `strategy.symbol_id`. Sin esto, la
    fila `Trade` de una entrada en ETHUSDT (con la estrategia en BTCUSDT)
    quedaría registrada como BTCUSDT.

    Cae a `strategy.symbol_id` si el output no dice nada -- grafos viejos,
    outputs de nodos de orden anteriores a este cambio."""
    for result in state.node_outputs.values():
        if not isinstance(result.output, dict):
            continue
        ids = [result.output.get("exchange_order_id"), *result.output.get("order_ids", [])]
        if entry_order_id in [str(i) for i in ids if i is not None] and result.output.get("symbol"):
            return str(result.output["symbol"])
    return state.run.graph.strategy.symbol_id


def _ensure_pending_trade(node, state: ExecutionState) -> None:
    """Crea la fila PENDING de `Trade` (modo `order_mode="independent"`)
    apenas la entrada se COLOCA (no cuando llena) -- idempotente
    (`create_pending_trade` no duplica si ya existe una para este
    `exchange_order_id`), así que da igual si stop-loss Y take-profit lo
    llaman ambos en la misma pasada. `entry_price` se aproxima con el close
    del tick actual (mismo criterio que `_compute_exit_level` ya usa para
    "precio de referencia") -- no hay un `price` real en el output de
    Market/LimitOrderExecutor para leer directo."""
    entry_order_ids = find_entry_order_ids(state)
    if not entry_order_ids:
        return
    strategy = state.run.graph.strategy
    price = float(state.tick.close)
    quantity = calc_quantity(price, strategy.capital, FULL_POSITION_PERCENT)
    entry_order_id = entry_order_ids[0]
    position_manager.create_pending_trade(
        state.run, symbol=_entry_symbol(state, entry_order_id), side=resolve_trade_side(state), quantity=quantity,
        entry_price=price, entry_client_order_id=entry_order_id, entry_exchange_order_id=entry_order_id,
        node=node,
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
        if order_mode == "independent":
            _ensure_pending_trade(node, state)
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
        if order_mode == "independent":
            _ensure_pending_trade(node, state)
        return NodeExecutionResult(output=plan)


@register_executor
class TrancheEntryExecutor(NodeExecutor):
    """Entrada partida en 3 tramos (docs/Estrategia Luis.md, sección 9:
    30/40/30 por defecto, configurable vía `node.config["tranches"]`) sobre
    los precios de un Order Block corriente arriba: Tranche1=`ob.top`,
    Tranche2=`ob.top - 50% del rango`, Tranche3=`ob.bottom` (para compra;
    para venta se invierte). Necesita un `bullish-ob`/`bearish-ob` conectado
    a la entrada -- sin eso, no coloca nada.

    A diferencia de `limit-order` (una sola orden), coloca 3 `LIMIT` reales
    y guarda el grupo en `context_data["_internal"]["_tranche_groups"]` -- lo lee
    `PaperBacktestRunner._on_execution_report` para cancelar las que sigan
    pendientes en cuanto CUALQUIERA de las 3 toque su TP y resetear el
    ciclo (mismo comportamiento que `cancel_pending_entries`/
    `context.reset()` del framework legacy: antes esto NUNCA se completaba
    del todo -- `entry_40`/`entry_last_30` seguían comentados en
    `strategy_conditions.py`).

    `symbol`: sobre qué par se colocan los 3 tramos. Vacío = el de la
    estrategia, ver `resolve_symbol`."""

    type_key = "tranche-entry"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)

        # No abrir un ciclo nuevo mientras uno anterior siga vivo -- PENDIENTE
        # o lleno, da igual. `_open_positions_count` (max-trades) solo cuenta
        # tramos ya LLENADOS; los tramos de un ciclo pueden quedar pendientes
        # (LIMIT sin tocar) durante muchas velas mientras el precio no llega
        # al Order Block, y en ese lapso max-trades vería 0 posiciones y
        # dejaría acumular ciclos nuevos sin límite (bug real encontrado en
        # verificación: docenas de tramos apilados al mismo precio). Esta
        # guarda usa `_tranche_groups` (vivo desde que se coloca hasta que
        # `cancel_pending_entries`/reset lo borra), no el conteo de fills.
        if internal_ns(state.run.context_data).get("_tranche_groups"):
            return NodeExecutionResult(output=None)

        ob = latest_record(upstream_output_by_type(node, state, _OB_TYPES))
        if ob is None:
            return NodeExecutionResult(output=None)

        strategy = state.run.graph.strategy
        symbol = resolve_symbol(node, state)
        side = resolve_trade_side(state)
        is_buy = side == Side.BUY.value
        top, bottom = float(ob["top"]), float(ob["bottom"])
        mid = top - 0.5 * (top - bottom)
        prices = [top, mid, bottom] if is_buy else [bottom, mid, top]
        percents = node.config.get("tranches", [30, 40, 30])
        if isinstance(percents, str):  # catálogo lo expone como texto "30,40,30" (sin tipo param de lista)
            percents = [float(p) for p in percents.split(",")]

        # A DIFERENCIA de market-order/limit-order, este nodo sigue colocando
        # contra `state.broker` (el simulador) a propósito: todo su ciclo de
        # vida depende del OCO del PaperBroker (`_tranche_groups`, la
        # cancelación de tramos hermanos en `execution_report_bridge`), y
        # Bitunix ni siquiera implementa `place_oco_order`. Llevarlo al
        # exchange real es una pieza aparte.
        order_ids, quantities = [], []
        for price, percent in zip(prices, percents):
            quantity = calc_quantity(price, strategy.capital, (percent / 100) * FULL_POSITION_PERCENT)
            order = OrderRequest(
                symbol=symbol, side=Side(side), quantity=quantity,
                order_type=OrderType.LIMIT, price=price,
            )
            ack, _ = state.broker.place_order(order)
            order_ids.append(ack.exchange_order_id)
            quantities.append(quantity)

        # sl/tp se construyen y guardan ACÁ (no vía stop-loss/take-profit
        # separados): esos nodos escriben a un único
        # `_pending_stop_loss`/`_pending_take_profit` compartido que se
        # pop-ea en el primer fill -- con 3 órdenes pendientes simultáneas,
        # la 2da/3ra en llenar encontraría el valor ya vaciado. Acá cada
        # grupo de tramos guarda su propio plan.
        #
        # Guardar el PLAN y no el nivel importa el doble en tramos: los tres
        # llenan a precios distintos (top / mitad / bottom del Order Block),
        # así que un TP por porcentaje tiene que dar tres niveles distintos.
        # Con un número precalculado los tres compartían el mismo, anclado
        # además al cierre de la vela que colocó las órdenes.
        sl_cfg = {
            "type": node.config.get("sl_type", "structure_atr"),
            "value": node.config.get("sl_value", 2),
            "atrMultiplier": node.config.get("atrMultiplier", 0.5),
        }
        tp_cfg = {
            "type": node.config.get("tp_type", "bb50_target"),
            "value": node.config.get("tp_value", 6),
        }
        sl_plan = _build_exit_plan(node, state, direction=-1, cfg=sl_cfg)
        tp_plan = _build_exit_plan(node, state, direction=1, cfg=tp_cfg)
        order_mode = node.config.get("order_mode", "oco")

        group_key = order_ids[0]
        internal_ns(state.run.context_data).setdefault("_tranche_groups", {})[group_key] = {
            "order_ids": order_ids, "sl": sl_plan, "tp": tp_plan, "order_mode": order_mode,
        }

        if order_mode == "independent":
            # Una fila PENDING de Trade por tramo -- cada una se activa (TP+SL
            # propios) independientemente cuando SU entrada llena, ver
            # execution_report_bridge.py. `tranche_group_key` las vincula
            # entre sí para la limpieza de pendientes-hermanas al cerrar.
            for order_id, price, quantity in zip(order_ids, prices, quantities):
                position_manager.create_pending_trade(
                    state.run, symbol=symbol, side=side, quantity=quantity,
                    entry_price=price, entry_client_order_id=order_id, entry_exchange_order_id=order_id,
                    node=node, tranche_group_key=group_key,
                )

        return NodeExecutionResult(output={
            "order_ids": order_ids, "quantities": quantities, "side": side, "prices": prices,
            "symbol": symbol,
        })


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
    """
    from marketdata.services import instantiate_broker
    from workflows.execution.live_manager import (
        connected_broker_subnode,
        resolve_broker_account_for_on_candle,
    )

    # Se resuelve el SUB-NODO (no solo la cuenta) porque de él sale el
    # `market`. El grafo se toca lo más tarde posible: con un sub-nodo propio
    # ya cableado no hace falta ir a buscar el trigger.
    subnode = connected_broker_subnode(node)
    owner = node
    if subnode is None:
        for trigger in state.run.graph.nodes.filter(type_id="on-candle"):
            subnode = connected_broker_subnode(trigger)
            if subnode is not None:
                owner = trigger
                break

    market = (subnode.config.get("market") if subnode is not None else None) or "spot"

    if subnode is None or subnode.type_id == "paperbroker":
        return "paper", market, state.broker

    # El interruptor "Use real broker" manda por encima del cableado: un
    # borrador que se está armando NO habla con el exchange aunque tenga la
    # cuenta enchufada. Se enciende a mano en el modal de Execute, y siempre
    # en un despliegue en vivo (`dispatch.py`). Sin él, todo -- saldos,
    # órdenes vivas, cancelaciones y colocaciones -- va al simulador.
    if not state.allow_real_broker:
        return "paper", market, state.broker

    account = resolve_broker_account_for_on_candle(owner, state.run.graph)
    if account is None:
        return "paper", market, state.broker

    # Sin try/except a propósito: si las credenciales están mal, la IP no
    # está en la whitelist o el broker no responde, se propaga y el motor
    # marca el nodo FAILED con el motivo real visible en el tab Logs. Con una
    # lista vacía en silencio, la causa más común de fallo (credenciales)
    # sería indistinguible de "la cuenta está limpia" -- justo la conclusión
    # equivocada. Si en un grafo concreto interesa que esto no corte la
    # pasada, para eso está el `On Error = Continue` del nodo.
    return f"{account.broker_id}:{account.name} ({market})", market, instantiate_broker(account)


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
                broker.cancel_order(order["symbol"], order["order_id"])
            cancelled = [str(o["order_id"]) for o in pendientes]
        else:
            cancelled = broker.cancel_open_orders(market, symbol)

        return NodeExecutionResult(output={
            "cancelled": cancelled,
            "count": len(cancelled),
            "symbol": symbol,
            "market": market,
            "source": source,
        })
