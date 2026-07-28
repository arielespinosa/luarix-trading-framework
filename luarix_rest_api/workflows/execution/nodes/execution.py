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
    resolve_trade_side,
    upstream_output_by_type,
)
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


def _compute_exit_level(node, state: ExecutionState, direction: int, cfg: dict | None = None) -> float:
    """direction=-1 (stop-loss, en contra) / +1 (take-profit, a favor).

    `type="structure_atr"` (direction=-1): fórmula real de
    docs/Estrategia Luis.md -- buy: `min(ob.bottom, last_swing_low) -
    0.5*ATR`, sell: `max(ob.top, last_swing_high) + 0.5*ATR`. Antes esto
    (junto con "rr") era un placeholder que caía al mismo % que "percent"
    (ya documentado en Fase 3/5) -- reemplazado acá. Necesita un
    `bullish-ob`/`bearish-ob`, un `swing-low`/`swing-high`, y un `atr`
    conectados corriente arriba (mismo grafo que ya calcula esa estructura
    para el score); si falta alguno, cae al cálculo por `%` (mismo
    fallback que ya existía).

    `type="bb50_target"` (direction=+1): `min(price*(1+value%), bb50.middle)`
    para compra / `max(...)` para venta -- mismo criterio que
    `calc_take_proffit` del framework legacy, necesita un `bollinger-bands`
    corriente arriba. `cfg` opcional -- por defecto `node.config`, pero
    `TrancheEntryExecutor` pasa su propio sub-config (`sl_type`/`sl_value`/
    `tp_type`/`tp_value`) para computar ambos niveles usando el MISMO nodo
    (necesita las mismas conexiones corriente arriba que un stop-loss/take-
    profit separado, evitando además una condición de carrera: si tranche-
    entry y stop-loss/take-profit fueran nodos hermanos independientes, el
    orden relativo en que el motor los ejecuta dentro de la misma pasada no
    está garantizado)."""
    cfg = cfg if cfg is not None else node.config
    kind = cfg.get("type", "percent")
    is_buy = resolve_trade_side(state) == Side.BUY.value
    price = float(state.tick.close)

    if kind == "price":
        return float(cfg.get("value", price))

    if kind == "structure_atr" and direction == -1:
        ob = latest_record(upstream_output_by_type(node, state, _OB_TYPES))
        swing_types = _SWING_LOW_TYPES if is_buy else _SWING_HIGH_TYPES
        swing = latest_record(upstream_output_by_type(node, state, swing_types))
        atr_snapshot = upstream_output_by_type(node, state, _ATR_TYPES)
        if ob and swing and atr_snapshot:
            atr = atr_snapshot["atr"]
            if is_buy:
                return min(ob["bottom"], swing["low"]) - 0.5 * atr
            return max(ob["top"], swing["high"]) + 0.5 * atr

    if kind == "bb50_target" and direction == 1:
        bb50 = upstream_output_by_type(node, state, _BB50_TYPES)
        if bb50:
            value = float(cfg.get("value", 6))
            pct_target = price * (1 + value / 100)
            return min(pct_target, bb50["middle"]) if is_buy else max(pct_target, bb50["middle"])

    value = float(cfg.get("value", 2))
    pct = value / 100
    sign = 1 if is_buy else -1
    return price * (1 + sign * direction * pct)


@register_executor
class MarketOrderExecutor(NodeExecutor):
    """Sin params funcionales en el catálogo — el lado sale de
    `resolve_trade_side` (el `entry-condition` que disparó esta pasada, si
    hay exactamente uno; si no, cae a `Strategy.side`, ver `_shared.py`)."""

    type_key = "market-order"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not _upstream_triggered(node, state):
            return NodeExecutionResult(output=None)

        strategy = state.run.graph.strategy
        side = resolve_trade_side(state)
        price = float(state.tick.close)
        quantity = calc_quantity(price, strategy.capital, FULL_POSITION_PERCENT)
        # PaperBroker.place_order() siempre crea una orden LIMIT internamente
        # (ver app/brokers/paper.py) — hay que pasar price explícito o
        # _filled() rompe con order.price=None.
        order = OrderRequest(
            symbol=strategy.symbol_id, side=Side(side), quantity=quantity,
            order_type=OrderType.MARKET, price=price,
        )
        ack, _ = state.broker.place_order(order)
        return NodeExecutionResult(output={
            "exchange_order_id": ack.exchange_order_id, "quantity": quantity, "side": side,
            "price": price,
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
    /tranche-entry, que ya recibían estructura además de su gate."""

    type_key = "limit-order"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)

        strategy = state.run.graph.strategy
        side = resolve_trade_side(state)
        price = _resolve_price(node, state)
        quantity = calc_quantity(price, strategy.capital, FULL_POSITION_PERCENT)
        order = OrderRequest(
            symbol=strategy.symbol_id, side=Side(side), quantity=quantity,
            order_type=OrderType.LIMIT, price=price,
        )
        ack, _ = state.broker.place_order(order)
        return NodeExecutionResult(output={
            "exchange_order_id": ack.exchange_order_id, "quantity": quantity, "side": side,
            "price": price,
        })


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
        state.run, symbol=strategy.symbol_id, side=resolve_trade_side(state), quantity=quantity,
        entry_price=price, entry_client_order_id=entry_order_id, entry_exchange_order_id=entry_order_id,
        node=node,
    )


@register_executor
class StopLossExecutor(NodeExecutor):
    """Solo calcula y guarda el nivel en context_data — el OCO real (o, en
    `order_mode="independent"`, la orden de SL independiente) se coloca
    cuando la orden de entrada efectivamente llena (ver
    `workflows/execution/execution_report_bridge.py`), no en este mismo
    pase, para no dejar la salida activa antes de tener posición abierta."""

    type_key = "stop-loss"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)
        level = _compute_exit_level(node, state, direction=-1)
        order_mode = node.config.get("order_mode", "oco")
        internal_ns(state.run.context_data)["_pending_stop_loss"] = level
        internal_ns(state.run.context_data)["_pending_stop_loss_mode"] = order_mode
        if order_mode == "independent":
            _ensure_pending_trade(node, state)
        return NodeExecutionResult(output=level)


@register_executor
class TakeProfitExecutor(NodeExecutor):
    """Mismo esquema que StopLossExecutor — solo calcula y guarda el nivel."""

    type_key = "take-profit"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if not gate_triggered(node, state):
            return NodeExecutionResult(output=None)
        level = _compute_exit_level(node, state, direction=1)
        order_mode = node.config.get("order_mode", "oco")
        internal_ns(state.run.context_data)["_pending_take_profit"] = level
        internal_ns(state.run.context_data)["_pending_take_profit_mode"] = order_mode
        if order_mode == "independent":
            _ensure_pending_trade(node, state)
        return NodeExecutionResult(output=level)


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
    `strategy_conditions.py`)."""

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
        side = resolve_trade_side(state)
        is_buy = side == Side.BUY.value
        top, bottom = float(ob["top"]), float(ob["bottom"])
        mid = top - 0.5 * (top - bottom)
        prices = [top, mid, bottom] if is_buy else [bottom, mid, top]
        percents = node.config.get("tranches", [30, 40, 30])
        if isinstance(percents, str):  # catálogo lo expone como texto "30,40,30" (sin tipo param de lista)
            percents = [float(p) for p in percents.split(",")]

        order_ids, quantities = [], []
        for price, percent in zip(prices, percents):
            quantity = calc_quantity(price, strategy.capital, (percent / 100) * FULL_POSITION_PERCENT)
            order = OrderRequest(
                symbol=strategy.symbol_id, side=Side(side), quantity=quantity,
                order_type=OrderType.LIMIT, price=price,
            )
            ack, _ = state.broker.place_order(order)
            order_ids.append(ack.exchange_order_id)
            quantities.append(quantity)

        # sl/tp se calculan y guardan ACÁ (no vía stop-loss/take-profit
        # separados): esos nodos escriben a un único
        # `_pending_stop_loss`/`_pending_take_profit` compartido que se
        # pop-ea en el primer fill -- con 3 órdenes pendientes simultáneas,
        # la 2da/3ra en llenar encontraría el valor ya vaciado. Acá cada
        # grupo de tramos guarda su propio nivel.
        sl_cfg = {"type": node.config.get("sl_type", "structure_atr"), "value": node.config.get("sl_value", 2)}
        tp_cfg = {"type": node.config.get("tp_type", "bb50_target"), "value": node.config.get("tp_value", 6)}
        sl_level = _compute_exit_level(node, state, direction=-1, cfg=sl_cfg)
        tp_level = _compute_exit_level(node, state, direction=1, cfg=tp_cfg)
        order_mode = node.config.get("order_mode", "oco")

        group_key = order_ids[0]
        internal_ns(state.run.context_data).setdefault("_tranche_groups", {})[group_key] = {
            "order_ids": order_ids, "sl": sl_level, "tp": tp_level, "order_mode": order_mode,
        }

        if order_mode == "independent":
            # Una fila PENDING de Trade por tramo -- cada una se activa (TP+SL
            # propios) independientemente cuando SU entrada llena, ver
            # execution_report_bridge.py. `tranche_group_key` las vincula
            # entre sí para la limpieza de pendientes-hermanas al cerrar.
            for order_id, price, quantity in zip(order_ids, prices, quantities):
                position_manager.create_pending_trade(
                    state.run, symbol=strategy.symbol_id, side=side, quantity=quantity,
                    entry_price=price, entry_client_order_id=order_id, entry_exchange_order_id=order_id,
                    node=node, tranche_group_key=group_key,
                )

        return NodeExecutionResult(output={
            "order_ids": order_ids, "quantities": quantities, "side": side, "prices": prices,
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
    indexan (Max Filled Operations, Item at Index)."""

    type_key = "open-positions"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if state.broker is None:
            return NodeExecutionResult(output=[])
        positions = []
        for entry, oco in _pair_entries_with_ocos(state.broker.state):
            if oco is not None and not oco.active:
                continue  # cerrada -> no es posición abierta
            positions.append(_serialize_open_position(entry, oco))
        return NodeExecutionResult(output=positions)


def _balance_source(node, state: ExecutionState):
    """`(etiqueta, dict asset->cantidad)` de la cuenta que le toca a ESTE nodo.

    Escalera de resolución, de lo más específico a lo más general:

    1. El sub-nodo Broker enchufado al slot `broker` de este mismo nodo. Si
       es `paperbroker` no hay cuenta real que resolver -- se lee el
       PaperBroker de la corrida, igual que hace `node_execution.py` al
       interceptarlo antes de buscar una `BrokerAccount`.
    2. `graph.data_broker_account`, que es lo único que existía antes de que
       hubiera sub-nodos... pero OJO: ese campo solo se llena al hacer
       deploy, así que en un grafo en draft siempre es `None`.
    3. El sub-nodo Broker del On Candle del grafo. Este es el caso normal en
       draft y el que evita tener que tirar un segundo cable desde el mismo
       nodo Bitunix hasta el Balance: si el trigger ya sabe de qué cuenta
       lee, el Balance hereda esa misma. Mismo fallback que
       `compile.py::_get_candles_account` usa para los `get-candles`.
    4. El PaperBroker de la corrida (`{"USDT": capital}`) -- respuesta
       honesta cuando no hay ninguna cuenta real en juego, y lo que hace que
       el nodo siga sirviendo en backtest.

    Los dos imports van adentro y no arriba porque `live_manager` importa
    `dispatch` -> `engine` -> este mismo paquete `nodes`: a nivel de módulo
    el ciclo revienta en cuanto algo importa `live_manager` primero (el
    gestor de feeds en vivo lo hace al arrancar). Mismo patrón que
    `_shared.py::resolve_df` con `get_history`.
    Spot o futuros NO es un parámetro de este nodo: sale del `market` del
    sub-nodo de conexión (Bitunix/Binance), que es donde vive el resto de la
    identidad de la cuenta. Así, cambiar el selector en el nodo Bitunix
    cambia lo que devuelve el Balance sin tocarlo, y cualquier otro nodo que
    en el futuro consulte la cuenta hereda la misma elección en vez de tener
    que repetirla.

    Los dos imports van adentro y no arriba porque `live_manager` importa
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

    graph = state.run.graph

    # El sub-nodo propio manda; si no hay, se hereda el del On Candle. Se
    # resuelve el SUB-NODO (no solo la cuenta) porque de él sale también el
    # `market`.
    subnode = connected_broker_subnode(node)
    owner = node
    if subnode is None:
        for trigger in graph.nodes.filter(type_id="on-candle"):
            subnode = connected_broker_subnode(trigger)
            if subnode is not None:
                owner = trigger
                break

    market = (subnode.config.get("market") if subnode is not None else None) or "spot"

    if subnode is not None and subnode.type_id == "paperbroker":
        return "paper", (state.broker.get_balance(market) if state.broker is not None else {})

    account = resolve_broker_account_for_on_candle(owner, graph)
    if account is None:
        return "paper", (state.broker.get_balance(market) if state.broker is not None else {})

    # Sin try/except a propósito: si las credenciales están mal, la IP no
    # está en la whitelist o el broker no responde, se propaga y el motor
    # marca el nodo FAILED con el motivo real visible en el tab Logs. Con un
    # `[]` en silencio la causa más común de fallo (credenciales) sería
    # indistinguible de "la cuenta está vacía". Si en un grafo concreto
    # interesa que un Balance roto no corte la pasada, para eso está el
    # `On Error = Continue` del propio nodo (`NodeErrorPolicy`).
    source = f"{account.broker_id}:{account.name} ({market})"
    return source, instantiate_broker(account).get_balance(market)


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
        source, raw = _balance_source(node, state)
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


@register_executor
class OpenOrdersExecutor(NodeExecutor):
    """Órdenes PENDIENTES (no llenadas, excluyendo piernas OCO) -- mismo
    filtro que `sync_operations_snapshot.pending_orders`, leído directo de
    `state.broker.state` por la misma razón de frescura que
    OpenPositionsExecutor."""

    type_key = "open-orders"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        if state.broker is None:
            return NodeExecutionResult(output=[])
        orders = [
            _serialize_pending_order(o)
            for o in state.broker.state.pending_orders
            if not o.is_oco_leg
        ]
        return NodeExecutionResult(output=orders)
