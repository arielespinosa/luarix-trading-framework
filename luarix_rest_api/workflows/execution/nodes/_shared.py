import pandas as pd

from workflows.execution.expr_template import resolve_node_template
from workflows.execution.types import ExecutionState

# Sentinel para caches por-corrida guardadas en `state.run` (ver
# `resolve_data_provider` abajo) -- distingue "todavía no calculado" de
# "calculado y el resultado real es `None`".
_UNSET = object()

# Concrete broker sub-node type -> Broker.code. These nodes carry no `config`
# (unlike the legacy generic "broker" node's dropdown) -- their identity IS
# the provider, so the mapping is explicit here rather than derived from
# `type_id.upper()` (which would silently break for a future type whose id
# doesn't uppercase-match its broker code). Lives in this lightweight,
# dependency-free module (not `execution/live_manager.py`, which pulls in
# `LiveMarketDataFeed`/`dispatch_candle`) so `workflows/viewsets/catalog.py`
# can import it too without the view layer reaching into the live-execution
# engine -- see the plan of enum de-duplication.
CONCRETE_BROKER_PROVIDER = {"binance": "BINANCE", "bitunix": "BITUNIX", "kucoin": "KUCOIN"}


def incoming_edges(node, state: ExecutionState) -> list:
    """Todas las aristas entrantes de `node` -- consulta el índice ya armado
    por `engine.py::execute()` (`state.edges_by_target`, poblado UNA vez por
    pasada, con `source_node__type`/`target_node__type` ya select_related)
    en vez de disparar una query nueva por nodo (`node.incoming_edges.all()`,
    un N+1 real confirmado con profiling: ~30 queries/vela en un grafo de
    complejidad media contra Supabase remoto, ~7s de BD/vela -- ver el plan
    de perf). Cae a la query real solo cuando `state.edges_by_target` no está
    poblado (tests que arman `ExecutionState` a mano sin pasar por el motor),
    mismo criterio de fallback que `engine.py::_should_skip_node` ya usaba
    para `db_edges`."""
    if state.edges_by_target is not None:
        return state.edges_by_target.get(node.pk, [])
    return list(node.incoming_edges.select_related("source_node__type", "target_node__type").all())


def outgoing_edges(node, state: ExecutionState) -> list:
    """Espejo de `incoming_edges` para aristas SALIENTES -- mismo índice
    (`state.edges_by_source`), mismo fallback."""
    if state.edges_by_source is not None:
        return state.edges_by_source.get(node.pk, [])
    return list(node.outgoing_edges.select_related("source_node__type", "target_node__type").all())


def _cached_backtest_run(state: ExecutionState):
    """`state.run.backtest_runs.first()`, cacheado en `state.run` -- la
    relación inversa (`BacktestRun.workflow_run`) no cambia durante una
    corrida, así que las dos veces que se consultaba por separado
    (`resolve_data_provider`/`resolve_capital`, cada una con su propia query
    sin cachear) eran N+1 duplicado del mismo dato -- ver el plan de perf.
    `try/except` preservado: el acceso puede no existir en los dobles de
    test que no modelan la relación inversa completa. `_UNSET` (no `None`)
    porque "no está en un backtest" es un resultado válido y real."""
    cache = getattr(state.run, "_backtest_run_cache", _UNSET)
    if cache is not _UNSET:
        return cache
    try:
        result = state.run.backtest_runs.first()
    except Exception:
        result = None
    state.run._backtest_run_cache = result
    return result


def run_symbol(run) -> str:
    """El par que opera ESTA corrida.

    En un BACKTEST es el `symbol` del `BacktestRun` -- el que el usuario eligió
    en el formulario de lanzamiento. En cualquier otro modo, el de la
    `Strategy`. Mismo criterio que `resolve_capital` ya aplica al capital:
    un backtest es un banco de pruebas, y sus parámetros de lanzamiento mandan
    sobre los de la estrategia mientras dura.

    Antes esto no existía y TODO leía `strategy.symbol_id`, lo que hacía
    imposible probar una lógica sobre otro activo: las velas eran del par del
    backtest pero las órdenes salían con el par de la estrategia, y el
    `PaperBroker` no comprueba el símbolo al llenar -- rellenaba órdenes de LTC
    con velas de BTC, y encima al precio del BTC la cantidad se redondeaba a
    cero. Por eso había una validación que directamente prohibía elegir otro
    par. Con este resolutor la validación sobra: el par del backtest es el par
    de todo lo que pasa dentro del backtest.

    Acepta un `WorkflowRun` (no un `ExecutionState`) para poder usarse también
    desde `execution_report_bridge`, que no tiene estado de pasada."""
    try:
        backtest_run = run.backtest_runs.first()
    except Exception:
        backtest_run = None
    if backtest_run is not None and backtest_run.symbol_id:
        return backtest_run.symbol_id
    return run.graph.strategy.symbol_id


def resolve_run_symbol(state: ExecutionState) -> str:
    """`run_symbol` desde una pasada, reusando la caché de `_cached_backtest_run`."""
    backtest_run = _cached_backtest_run(state)
    if backtest_run is not None and backtest_run.symbol_id:
        return backtest_run.symbol_id
    return state.run.graph.strategy.symbol_id


def resolve_data_provider(state: ExecutionState) -> str | None:
    """El proveedor real (ej. "binance") para leer/escribir en `Candle` en
    esta corrida -- prefiere el `data_source_account` de un backtest (si no
    es PAPER), si no el `data_broker_account` elegido para el grafo en vivo.
    `None` significa "sin contexto de broker real" -- quien llama decide si
    eso es fatal (una escritura necesita un proveedor concreto) o está bien
    (una lectura puede escanear por símbolo sin filtrar por proveedor, ver
    marketdata.services.get_history/get_recent_history).

    Usado por `SaveCandleExecutor`/`GetCandlesExecutor` (nodes/database.py).
    NO usado por `resolve_df` de abajo a propósito -- ese helper nunca cayó
    de vuelta a `graph.data_broker_account` (solo backtest), y agregarle ese
    fallback ahora cambiaría su comportamiento ya probado en vivo (pasaría
    de escanear por símbolo sin filtrar a filtrar por partición) sin que
    nadie lo haya pedido -- fuera de alcance para este cambio.

    Cacheado en `state.run` (mismo patrón que `_fetch_higher_timeframe_df`'s
    `_htf_df_cache`, ver abajo) -- el mismo objeto `WorkflowRun` vive TODA la
    corrida (ver `PaperBacktestRunner.run()`), y ni `backtest_run.
    data_source_account` ni `graph.data_broker_account` cambian entre ticks,
    así que recalcularlo en cada llamada (antes: una query de FK reverso sin
    cachear, en cada `get-candles`/`save-candle`/orden que dimensiona tamaño)
    era puro N+1 -- ver el plan de perf. `_UNSET` (no `None`) porque `None` es
    un resultado válido y real de esta función ("sin contexto de broker")."""
    cache = getattr(state.run, "_data_provider_cache", _UNSET)
    if cache is not _UNSET:
        return cache
    backtest_run = _cached_backtest_run(state)
    if backtest_run is not None and backtest_run.data_source_account.broker_id != "PAPER":
        result = backtest_run.data_source_account.broker_id.lower()
    else:
        graph = state.run.graph
        result = graph.data_broker_account.broker_id.lower() if graph.data_broker_account is not None else None
    state.run._data_provider_cache = result
    return result


# Tipos de nodo cuyo output puede alimentar el puerto "in" (data_type
# "candles") de un nodo SMC/indicador -- ver `_resolve_upstream_candles`.
_CANDLE_SOURCE_TYPES = ("get-candles", "on-candle")


def dataframe_from_candle_records(candles: list) -> pd.DataFrame:
    """Inverso de `records()` (más abajo en este archivo) -- reconstruye el
    DataFrame que un `get-candles` ya calculó ESTE MISMO tick (orden
    topológico: corre antes que cualquier nodo colgado de su "out"), con el
    mismo índice/columnas que el camino de BD de `resolve_df` produce, para
    que `.indicators`/`.smc` no vean ninguna diferencia según de dónde
    vinieron las velas. Público (sin `_`): también lo usa `SaveCandleExecutor`
    para persistir en bloque un lote de velas que le llega desde un
    `get-candles` conectado a su entrada -- ver la revisión nodo-a-nodo del
    grupo Database Operations."""
    df = pd.DataFrame(candles)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"], format="ISO8601")
    if "close_time" in df.columns:
        df["close_time"] = pd.to_datetime(df["close_time"], format="ISO8601")
    return df.set_index("date", drop=False)


def _resolve_upstream_candles(node, state: ExecutionState) -> pd.DataFrame | None:
    """El DataFrame que provee el `get-candles`/`on-candle` conectado al
    puerto "in" de `node`, si hay uno -- ver el plan de wiring de velas.

    Nodos SMC/indicadores son agnósticos a temporalidad POR DISEÑO: leen lo
    que sea que llegue por su arista de entrada, nunca un `config.timeframe`
    propio (ese campo nunca fue un param oficial de su catálogo -- si
    aparece en `config` es dato suelto, de un error real de carga de una
    estrategia, y se ignora a propósito). El tipo de cada puerto "in" de
    estos 22 nodos ya está declarado `data_type: "candles"` en el catálogo
    -- este es el primer lugar que de verdad lo honra.

    Si hay MÁS de una arista de candles al mismo puerto "in" (caso real,
    decisión explícita del usuario: dejarlo así por ahora en vez de
    rechazarlo), se toma la PRIMERA encontrada -- una validación más
    estricta queda pendiente para otra sesión."""
    for edge in incoming_edges(node, state):
        if edge.target_port != "in":
            continue
        source_node = state.executed_nodes.get(edge.source_node_id)
        if source_node is None or source_node.type_id not in _CANDLE_SOURCE_TYPES:
            continue
        if source_node.type_id == "on-candle":
            return state.df
        result = state.node_outputs.get(edge.source_node_id)
        if result is None or not isinstance(result.output, dict):
            continue
        candles = result.output.get("candles")
        if candles is None:
            continue
        return dataframe_from_candle_records(candles)
    return None


def _fetch_higher_timeframe_df(node, state: ExecutionState, timeframe: str) -> pd.DataFrame:
    """`default_timeframe` explícito de `resolve_df` -- trae esa ventana
    directo de `marketdata.services.get_history()` (mismo patrón que ya usa
    `PaperBacktestRunner`, sin `ensure_coverage` -- asume datos ya
    cacheados, igual que la ventana del propio trigger)."""
    # El par de la CORRIDA, no el de la estrategia: en un backtest sobre otro
    # activo, traer aquí el marco superior del par de la estrategia mezclaría
    # dos mercados distintos dentro de la misma decisión.
    simbolo = resolve_run_symbol(state)
    # Cache en memoria por (symbol, timeframe, fecha del tick) sobre `state.run`
    # -- el mismo objeto WorkflowRun se reusa en TODAS las pasadas de un
    # backtest (ver PaperBacktestRunner.run()), así que sobrevive entre ticks
    # sin necesitar persistencia (un DataFrame no es JSON-serializable, no
    # puede ir en context_data). Sin esto, un trigger de 4h re-consulta la
    # MISMA ventana diaria completa a Postgres hasta 6 veces por día.
    cache = getattr(state.run, "_htf_df_cache", None)
    if cache is None:
        cache = {}
        state.run._htf_df_cache = cache
    cache_key = (simbolo, timeframe, state.tick.open_time.date())
    if cache_key in cache:
        return cache[cache_key]

    from marketdata.services import get_history

    backtest_run = state.run.backtest_runs.first()
    provider = None
    if backtest_run is not None and backtest_run.data_source_account.broker_id != "PAPER":
        provider = backtest_run.data_source_account.broker_id.lower()

    start = state.tick.open_time - pd.Timedelta(days=730)  # ventana amplia, suficiente para ATR/estructura anual
    df = get_history(simbolo, timeframe, start, state.tick.open_time, provider=provider)
    df = df.set_index("date", drop=False) if "date" in df.columns and df.index.name != "date" else df
    cache[cache_key] = df
    return df


def resolve_df(node, state: ExecutionState, default_timeframe: str | None = None) -> pd.DataFrame:
    """La ventana de velas que un nodo SMC/indicador debe analizar.

    Orden de prioridad:
    1. `default_timeframe`, si el CALLER (no el nodo) lo pasa explícito --
       reservado para nodos que SIEMPRE necesitan un timeframe superior fijo
       (ej. semester-range/yearly-range), sin usuarios reales hoy.
    2. El `get-candles`/`on-candle` conectado al puerto "in" de `node`, si
       hay uno (`_resolve_upstream_candles`) -- el mecanismo real, agnóstico
       a temporalidad: el nodo lee lo que sea que le llegue por su arista.
    3. `state.df` (la vela nativa del trigger) -- fallback para un nodo sin
       ninguna arista de candles conectada, comportamiento sin cambios."""
    if default_timeframe:
        return _fetch_higher_timeframe_df(node, state, default_timeframe)

    upstream = _resolve_upstream_candles(node, state)
    if upstream is not None:
        return upstream

    return state.df


def upstream_output_by_type(node, state: ExecutionState, type_ids: tuple[str, ...]):
    """Busca, entre los nodos conectados a la entrada, el output del primer
    upstream cuyo `type_id` esté en `type_ids` -- desambigua por TIPO de
    nodo, no por forma del output (los registros de order-block/swing-high/
    swing-low comparten columnas OHLC nativas como "low"/"high", así que
    "¿tiene la clave 'low'?" no alcanza para saber cuál es cuál). Usado por
    nodos que necesitan la ESTRUCTURA de un Order Block/swing/indicador
    corriente arriba (ej. la fórmula real de SL con ATR), no solo si
    disparó o no (a diferencia de `_upstream_triggered`)."""
    for edge in incoming_edges(node, state):
        source_node = state.executed_nodes.get(edge.source_node_id)
        if source_node is None or source_node.type_id not in type_ids:
            continue
        result = state.node_outputs.get(edge.source_node_id)
        if result is not None:
            return result.output
    return None


def latest_record(output) -> dict | None:
    """El último registro de una lista de records (ej. order blocks, swings
    -- los accessors de pandas_luarix preservan orden cronológico, último =
    más reciente), o el dict tal cual si ya es un snapshot único (ej.
    bollinger-bands/atr)."""
    if isinstance(output, list):
        return output[-1] if output else None
    if isinstance(output, dict):
        return output
    return None


def upstream_value(node, state: ExecutionState):
    """El valor conectado a la (primera) entrada de `node` -- el motor ya
    ejecutó ese nodo antes (orden topológico), su resultado está en
    `state.node_outputs`. Genérico sobre cualquier nodo de un solo puerto de
    entrada (Set/Get Variable, los de Debug) -- a diferencia de
    `upstream_output_by_type`, no desambigua por tipo, toma el primer
    upstream con resultado."""
    for edge in incoming_edges(node, state):
        upstream = state.node_outputs.get(edge.source_node_id)
        if upstream is not None:
            return upstream.output
    return None


def truthy_output(output) -> bool:
    """¿El output de un nodo cuenta como "disparó"?

    Casi siempre es `bool(output)` a secas. La excepción son los gates
    booleanos -- `IfExecutor` y `MaxFilledOperationsExecutor` -- que NO emiten
    un bool sino un dict con el detalle de la evaluación
    (`{"result": False, "conditions": [...], ...}`). Un dict no vacío es
    truthy SIEMPRE, así que un IF en `False` seguía contando como disparo
    para todo lo que lo leyera por esta vía: la única razón por la que un IF
    llegaba a bloquear algo era la poda de rama del motor
    (`engine.py::_should_skip_node`), y esa poda exige que TODOS los cables
    de entrada del nodo vengan del gate por el puerto cerrado. Basta un
    segundo cable desde un nodo normal -- p. ej. el Order Block que un
    `limit-order` necesita enchufado para leerle el precio de entrada -- para
    que el nodo deje de ser podable y entonces el `False` del IF se volviera
    invisible: la orden se colocaba en cada vela.

    `engine.py::_should_skip_node` ya leía `output["result"]` con este mismo
    criterio; esto lo hace consistente en el otro lado del motor.
    """
    if isinstance(output, dict) and "result" in output:
        return bool(output["result"])
    return bool(output)


def gate_edge_is_open(edge, state: ExecutionState) -> bool | None:
    """¿Esta arista viene de un gate booleano por el puerto que SÍ disparó?

    `None` = la pregunta no aplica (el upstream no es un gate de dos puertos,
    o todavía no corrió), y quien llama sigue con su criterio normal.

    Existe porque `truthy_output` por sí solo no basta: mira el resultado del
    gate pero IGNORA por qué puerto salió el cable. Un nodo colgado del
    puerto `false` de un IF que da `False` está en la rama ABIERTA -- el
    motor no lo poda, correctamente -- pero `gate_triggered` leía ese `False`
    y no disparaba. Resultado: la rama `false` de un IF no ejecutaba nada,
    nunca. Con `false` colgando un limit-order, la orden jamás se colocaba
    aunque el log dijera que el nodo corrió bien.

    El criterio es el mismo que `engine.py::_should_skip_node` usa para
    podar: `True -> puerto "true"`, `False -> puerto "false"`. Acá solo se
    aplica del otro lado del motor, para que poda y disparo digan lo mismo.
    """
    source_node = state.executed_nodes.get(edge.source_node_id)
    if source_node is None:
        return None
    source_ports = {p["id"] for p in source_node.type.outputs}
    if not ("true" in source_ports and "false" in source_ports):
        return None
    result = state.node_outputs.get(edge.source_node_id)
    if result is None:
        return None
    gate_result = result.output.get("result") if isinstance(result.output, dict) else None
    if gate_result is None:
        return None
    return bool(gate_result) is (edge.source_port == "true")


# `data_type` de un puerto de entrada que recibe DATOS, no una señal de
# disparo: la estructura de un Order Block, la serie de un ATR, las velas de un
# trigger, o un sub-nodo de configuración. Un cable que llega a uno de estos
# NUNCA es la compuerta del nodo.
_NON_GATE_DATA_TYPES = ("structure", "series", "candles", "chart", "broker")


def gate_port_ids(node) -> set[str] | None:
    """Qué puertos de entrada de `node` cuentan como COMPUERTA, según su propia
    definición de catálogo. `None` = no se pudo determinar (nodo falso en un
    test, puertos dinámicos sin declarar), y entonces quien llama se queda con
    el criterio de antes: mirar todas las aristas.

    Existe por un bug real y grave: `gate_triggered`/`_upstream_triggered`
    ignoraban `edge.target_port` por completo y hacían un OR sobre TODAS las
    aristas entrantes. Un `limit-order` con esto cableado --

        node_9(if).true       -> node_11.in          (la compuerta)
        node_1(on-candle).out -> node_11.structure   (datos)

    -- colocaba una orden EN CADA VELA aunque el IF diera False, porque la
    vela que entra por `structure` es un dict no vacío, o sea truthy, y el OR
    la tomaba por señal de disparo. El usuario lo vio en sus logs: tres velas
    seguidas con `if: {"result": false}` y, debajo, "Orden limit order
    colocada". Un backtest entero invalidado sin un solo error.

    El catálogo ya distinguía los dos tipos de puerto (`data_type: "any"`/
    `"signal"` para las compuertas; `"structure"`/`"series"`/`"candles"` para
    los datos; `is_subnode_slot` para la configuración) -- solo faltaba que el
    motor lo honrara."""
    inputs = getattr(getattr(node, "type", None), "inputs", None)
    if not inputs:
        return None
    gates = {
        port["id"]
        for port in inputs
        if not port.get("is_subnode_slot") and port.get("data_type") not in _NON_GATE_DATA_TYPES
    }
    return gates or None


def _edge_is_from_subnode(edge) -> bool:
    """¿El origen de esta arista es un SUB-NODO (Broker, Chart, Use in chart)?

    Un sub-nodo es configuración, no una señal: `is_executable=False`, nunca
    corre por su propio executor y por tanto nunca produce output. Con la
    compuerta en AND eso lo convertiría en un cable permanentemente cerrado, y
    cualquier nodo con un Broker enchufado no dispararía JAMÁS (lo detectaron
    los tests de `cancel-all-orders` y de enrutado de órdenes en cuanto el AND
    entró).

    Se comprueba por el ORIGEN y no solo por el puerto porque `gate_port_ids`
    puede devolver `None` (nodo sin tipo declarado), y en ese caso el filtro
    por puerto no protege. El motor ya hace la misma exclusión en su chequeo de
    inputs ausentes (`engine.py`, `subnode_slot_ports`)."""
    source = getattr(edge, "source_node", None)
    return getattr(getattr(source, "type", None), "node_kind", None) == "subnode"


def _is_gate_edge(edge, gate_ports: set[str] | None) -> bool:
    """¿Esta arista llega al puerto de compuerta del nodo?

    Nunca si viene de un sub-nodo. Por lo demás: el puerto manda, y sin
    puertos conocidos (`None`) cuentan todas."""
    if _edge_is_from_subnode(edge):
        return False
    return gate_ports is None or edge.target_port in gate_ports


def _edge_is_open(edge, state: ExecutionState) -> bool:
    """¿Este cable concreto está dando luz verde?

    Un gate booleano (IF, Max Filled Operations) se juzga por su PUERTO de
    salida y no por la truthiness del resultado: colgar del puerto `false` de
    un IF significa "dispara cuando dé False" -- ver `gate_edge_is_open`.
    Cualquier otro upstream, por la truthiness de su output.

    Un upstream que NO corrió cuenta como CERRADO. Es la dirección
    conservadora en un motor que mueve dinero: ante la duda, no se opera."""
    por_puerto = gate_edge_is_open(edge, state)
    if por_puerto is not None:
        return por_puerto
    upstream = state.node_outputs.get(edge.source_node_id)
    return upstream is not None and truthy_output(upstream.output)


def _all_gates_open(node, state: ExecutionState, skip_source_types: tuple[str, ...] = ()) -> bool:
    """¿Están abiertos TODOS los cables que llegan a la compuerta de `node`?

    ⚠ Esto es AND, y antes era OR. Cambio de comportamiento pedido
    explícitamente por el usuario: "un nodo debe esperar a tener todos sus
    inputs llenos para avanzar; si le falta 1, ese nodo no avanza".

    Por qué el AND es lo correcto y no solo lo pedido: con OR, dos gates en
    paralelo sobre el mismo nodo hacían que CUALQUIERA de los dos lo
    disparara, así que un gate de riesgo colocado en paralelo no protegía
    nada. Estaba documentado como una trampa a evitar ("un gate de riesgo debe
    ir EN SERIE, no en paralelo") en vez de arreglado. Con AND, en serie y en
    paralelo significan lo mismo y la trampa desaparece.

    Sin ningún cable de compuerta -> `False`: un nodo de ejecución sin señal
    no dispara. (Los triggers no pasan por acá; tienen su propio executor.)

    `skip_source_types` deja fuera del AND los upstreams cuyo output es una
    REFERENCIA y no una señal -- ver `gate_triggered`."""
    gate_ports = gate_port_ids(node)
    abiertos = 0
    for edge in incoming_edges(node, state):
        if not _is_gate_edge(edge, gate_ports):
            continue
        source_node = state.executed_nodes.get(edge.source_node_id)
        if source_node is not None and source_node.type_id in skip_source_types:
            continue
        if not _edge_is_open(edge, state):
            return False
        abiertos += 1
    return abiertos > 0


def _upstream_triggered(node, state: ExecutionState) -> bool:
    """¿Debe este nodo de ejecución hacer su trabajo en esta pasada?

    El motor no poda el sub-grafo según resultados condicionales (sin
    if/switch reales) — los nodos de ejecución se auto-gatillan mirando lo que
    llega a su COMPUERTA. Dos filtros, los dos necesarios:

    · Solo cuentan las aristas que llegan a un puerto de compuerta. Las que
      llegan a un puerto de DATOS (`structure`, `reference`, sub-nodos) se
      ignoran -- ver `gate_port_ids` para el bug real que esto arregla.
    · De esas, tienen que estar abiertas TODAS (AND) -- ver `_all_gates_open`.
    """
    return _all_gates_open(node, state)


# Tipos de nodo cuyo output es una referencia de ESTRUCTURA (order block,
# swing, atr, bandas), no una señal de disparo -- casi siempre truthy
# (lista/dict no vacío) independientemente de si la señal real ocurrió.
_STRUCTURE_DATA_TYPES = ("bullish-ob", "bearish-ob", "swing-high", "swing-low", "atr", "bollinger-bands")


def gate_triggered(node, state: ExecutionState) -> bool:
    """Como `_upstream_triggered`, con un segundo filtro por TIPO DE NODO
    corriente arriba (`_STRUCTURE_DATA_TYPES`) además del filtro por puerto.

    Los dos filtros atacan el mismo problema desde lados distintos, y hacen
    falta los dos:

    · Por PUERTO (`gate_port_ids`, en `_upstream_triggered`): descarta lo que
      llega a `structure`/`reference`/sub-nodos. Es el filtro fuerte -- lo
      dice la topología, no el tipo del vecino.
    · Por TIPO de upstream: red de seguridad para un Order Block cableado por
      error al puerto `in` en vez de a `structure`. Su output es una lista no
      vacía casi siempre, así que sin esto se leería como disparo permanente.

    Igual que `_upstream_triggered`, hacen falta TODAS las compuertas abiertas
    (AND, ver `_all_gates_open`), y una arista que viene de un gate booleano se
    juzga por su PUERTO de salida (`gate_edge_is_open`): colgar del puerto
    `false` de un IF significa "dispara cuando dé False", no "dispara si su
    resultado es truthy"."""
    return _all_gates_open(node, state, skip_source_types=_STRUCTURE_DATA_TYPES)


def resolve_trade_side(state: ExecutionState) -> str:
    """Qué lado ("BUY"/"SELL") usar para colocar/calcular una orden.

    Antes SIEMPRE `strategy.side` (estático para toda la corrida, ver
    `MarketOrderExecutor`/etc.) -- una estrategia real con rutas separadas
    `long_entry`/`short_entry` (cada una con su propio scoring/threshold
    corriente arriba) colocaba la MISMA orden sin importar cuál disparó,
    porque el `side` (Long/Short) del catálogo de `entry-condition` era
    puramente decorativo (ver `EntryConditionExecutor`).

    Ahora: si EXACTAMENTE un nodo `entry-condition` ya ejecutado en esta
    pasada disparó (`truthy_output` de su resultado), usa el `side` de ESE
    nodo -- así el grafo decide la dirección, no un campo estático de la
    estrategia. Si ninguno disparó (ej. una orden conectada directo a un
    trigger, sin `entry-condition` en el medio) o si dispararon varios a la
    vez (ambiguo -- no debería pasar en el patrón long/short mutuamente
    excluyente, pero no se asume), cae a `strategy.side` -- comportamiento
    sin cambios para cualquier grafo que nunca tuvo un `entry-condition`."""
    fired_sides = []
    for pk, result in state.node_outputs.items():
        node = state.executed_nodes.get(pk)
        if node is not None and node.type_id == "entry-condition" and truthy_output(result.output):
            fired_sides.append(str(node.config.get("side", "long")).lower())

    if len(fired_sides) == 1:
        return "SELL" if fired_sides[0] == "short" else "BUY"

    return state.run.graph.strategy.side


def resolve_order_side(node, state: ExecutionState) -> str:
    """El lado de ESTA orden: lo que diga el nodo, y si no, lo inferido.

    `resolve_trade_side` (arriba) adivina la dirección a partir de qué
    `entry-condition` disparó, y cae a `Strategy.side` -- un campo estático
    que se fijó al crear la estrategia -- cuando no hay ninguno. Eso deja el
    lado de la orden implícito y dependiente de nodos que pueden ni existir
    en el grafo: exactamente la ambigüedad que reportó el usuario ("¿cómo
    sabe si va a ser long o short?").

    Con `side` = "buy"/"sell" en el propio nodo, la orden dice lo que es y se
    acabó la adivinanza. `side` = "auto" (por defecto) conserva el
    comportamiento anterior intacto, así que ningún grafo existente cambia."""
    configured = str(node.config.get("side") or "auto").strip().lower()
    if configured in ("buy", "long"):
        return "BUY"
    if configured in ("sell", "short"):
        return "SELL"
    return resolve_trade_side(state)


def resolve_symbol(node, state: ExecutionState) -> str:
    """El par sobre el que actúa ESTE nodo: el suyo si lo tiene, si no el de
    la estrategia.

    Historia corta: 0065 le dio un `symbol` propio a `open-orders`/
    `cancel-all-orders`, 0067 se lo quitó ("una estrategia opera UN símbolo")
    y pasó a leer `strategy.symbol_id` a secas. Lo segundo arregló la
    duplicación pero se llevó por delante la flexibilidad: un grafo no podía
    mirar las pendientes de otro par, ni cubrir en un par distinto al que
    dispara la señal, ni cancelar la pata que quedó viva en otro mercado.

    Esta es la tercera versión y la que concilia las dos: el campo existe,
    pero VACÍO significa "el de la estrategia" -- que es lo que hace el 99%
    de los grafos, sin escribir nada y sin nada que mantener sincronizado a
    mano. Mismo patrón que `get-candles` ya usa para su `symbol`/`timeframe`/
    `broker` (migración 0068), y que `resolve_order_side` usa para el lado.

    Se normaliza en MAYÚSCULAS: los exchanges esperan "BTCUSDT", y un
    "btcusdt" escrito a mano en el modal no debería ser la causa de un 400
    del broker."""
    configured = str(node.config.get("symbol") or "").strip().upper()
    return configured or resolve_run_symbol(state)


def resolve_capital(state: ExecutionState) -> float:
    """El capital sobre el que se dimensiona una orden en ESTA corrida.

    En un BACKTEST es el `initial_capital` del `BacktestRun` -- el número que
    el usuario escribió al lanzarlo. En cualquier otro modo, el
    `Strategy.capital`.

    Antes se usaba SIEMPRE `strategy.capital`, y eso hacía que un backtest
    mintiera de dos formas a la vez: `PaperBacktestRunner` arranca el
    `PaperBroker` y las estadísticas con `run.initial_capital`
    (`paper_runner.py`), pero las órdenes se dimensionaban con el de la
    estrategia. Dos números distintos para la misma cosa.

    El caso real que lo destapó: estrategia con capital 100, backtest lanzado
    con 1000. Cada orden se dimensionaba al 2% de 100 = 2 USD y, al precio del
    BTC, `calc_quantity` redondeaba eso a CERO -- órdenes fantasma que llenaban
    y "ganaban" sin mover el balance ni un céntimo.

    Mismo cache que `resolve_data_provider` (`_cached_backtest_run`, ver
    arriba) -- antes cada una disparaba su propia query sin cachear sobre
    la MISMA relación inversa."""
    backtest_run = _cached_backtest_run(state)
    if backtest_run is not None and backtest_run.initial_capital:
        return float(backtest_run.initial_capital)
    return float(state.run.graph.strategy.capital)


# `calc_quantity` exige 0 < percent < 1 ESTRICTO, así que "todo el capital"
# no es representable: 0.99 es la aproximación que se usaba hardcodeada.
MAX_SIZE_PERCENT = 0.99


def resolve_order_percent(node, default_pct: float = 99.0) -> float:
    """Qué fracción del capital arriesga esta orden, de su `size_pct`.

    Antes era `FULL_POSITION_PERCENT` (0.99) hardcodeado en los dos nodos de
    orden: CUALQUIER orden comprometía el 99% del capital de la estrategia,
    sin forma de decir otra cosa desde el grafo. Para probar en una cuenta
    real eso es justo lo que no se quiere.

    Se recorta a `MAX_SIZE_PERCENT` en vez de reventar: un 100 escrito a mano
    es una intención clarísima ("todo"), y hacer fallar la orden por el
    límite abierto del intervalo sería un tecnicismo."""
    try:
        pct = float(node.config.get("size_pct", default_pct))
    except (TypeError, ValueError):
        pct = default_pct
    if pct <= 0:
        pct = default_pct
    return min(pct / 100, MAX_SIZE_PERCENT)


def json_safe(value):
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "item"):  # escalares numpy (float64/int64/bool_) -> tipo Python nativo
        return value.item()
    return value


def records(df):
    if df is None or df.empty:
        return []
    return [{key: json_safe(value) for key, value in record.items()} for record in df.to_dict("records")]


# Cuántas velas hacia atrás sigue contando un evento como "recién ocurrido".
# 10 y no 1 a propósito: la reacción institucional a una barrida/divergencia
# rara vez cabe en la vela que la confirma, y el usuario necesita margen para
# que el precio llegue al Order Block.
DEFAULT_MAX_AGE_BARS = 10


def recent_cutoff(source_df, node, default: int = DEFAULT_MAX_AGE_BARS, state: ExecutionState | None = None):
    """Índice de la vela a partir de la cual un evento se considera vigente:
    la `max_age_bars`-ésima contando desde el final de `source_df`.

    Solo para detectores de EVENTOS -- las dos divergencias y liquidity sweep.
    Los de ZONA (order blocks, equal high/low) no caducan: siguen vigentes
    hasta que el precio los mitiga, y un nivel viejo sin barrer acumula MÁS
    liquidez, no menos; su filtro es `include_mitigated=False`.

    Existe porque los detectores calculan sobre TODA la ventana que cargó el
    motor (500 velas por defecto, ver
    `marketdata.services.get_recent_history`) y devolvían cada evento
    encontrado en ese año y pico de historia. Como
    `WeightedScoreExecutor` solo mira `bool(output)`, una lista con 18
    divergencias viejas pesaba igual que una con la de esta misma vela: la
    señal estaba encendida permanentemente y el score dejaba de discriminar.

    Se filtra la SALIDA, no la ventana de cálculo: la detección necesita las
    500 velas para encontrar pivotes fiables, lo que sobra son los eventos
    rancios. `max_age_bars <= 0` desactiva el filtro (comportamiento previo).

    Devuelve `None` cuando no hay que filtrar, para que quien llama se ahorre
    la comparación. `state` es opcional -- solo lo pasan los call sites cuyo
    `max_age_bars` es `expression_toggle` (ej. `liquidity-sweep`); sin él,
    comportamiento sin cambios para quien no lo necesita (ej. las
    divergencias en `classic.py`, todavía no revisadas)."""
    raw = node.config.get("max_age_bars", default)
    if state is not None and isinstance(raw, str) and "{{" in raw:
        raw = resolve_node_template(raw, node, state)
    try:
        max_age = int(raw)
    except (TypeError, ValueError):
        max_age = default
    if max_age <= 0 or source_df is None or source_df.empty:
        return None
    return source_df.index[-min(max_age, len(source_df))]


# Distancia máxima al precio para que un nivel de liquidez siga siendo
# operable. 5% y no menos: en diario es aproximadamente el ancho de la BB50 y
# un movimiento de pocos días, o sea liquidez a la que el precio puede llegar
# de verdad. Ajustar según símbolo/timeframe -- es la primera perilla a tocar
# si la señal se queda muda o si suma de más.
DEFAULT_MAX_DISTANCE_PCT = 5.0


def groups_near_price(groups, price_col: str, state: ExecutionState, node,
                      default: float = DEFAULT_MAX_DISTANCE_PCT):
    """Los grupos de niveles iguales que caen dentro de `max_distance_pct` del
    cierre actual.

    "Liquidez CERCANA" es criterio explícito de la estrategia (Estrategia
    Luis.md §4), y sin esto no existía: `equal_high`/`equal_low` devuelven
    todos los grupos no mitigados de la ventana de 500 velas, así que un
    mínimo igual en 40.000 con el precio en 90.000 puntuaba lo mismo que uno
    pegado al precio. Como esa señal vale 30 puntos -- la de más peso de
    `puntuaciones.md` -- estaba encendida casi siempre y el score no
    discriminaba.

    El precio del nivel es la media de la columna del lado (`high` para
    máximos iguales, `low` para mínimos), la misma convención que usa
    `_groups_to_records` en el accessor.

    `max_distance_pct <= 0` desactiva el filtro.

    OJO: esto filtra SOLO lo que puntúa. La lista `groups` cruda sigue yendo
    entera a `NodeExecutionResult.groups`, que es de donde
    `indicator_persistence.py` saca las filas de `EqualLevel` para el gráfico
    -- en el chart se siguen viendo todos los niveles, cerca y lejos."""
    raw = node.config.get("max_distance_pct", default)
    # `expression_toggle` -- puede traer un token `{{ $node[...] }}`, no solo
    # un número fijo. Un valor NO-string (Fixed mode ya escribe un número
    # real) pasa sin tocar; un token sin resolver cae al default vía el
    # mismo `except` de abajo (`float()` sobre el texto crudo del token
    # falla igual que sobre cualquier otro string no numérico).
    if isinstance(raw, str) and "{{" in raw:
        raw = resolve_node_template(raw, node, state)
    try:
        max_pct = float(raw)
    except (TypeError, ValueError):
        max_pct = default
    if max_pct <= 0 or not groups:
        return groups

    price = float(state.tick.close)
    if price == 0:
        return groups
    limit = max_pct / 100
    return [g for g in groups if abs(float(g[price_col].mean()) - price) / price <= limit]


def filter_recent(df, cutoff):
    """Filas de `df` en o después de `cutoff`. Los detectores devuelven filas
    tomadas del df fuente (`df.loc[...]` / `df.iloc[...]`), así que comparten
    su índice y esta comparación vale tanto si es un DatetimeIndex como si es
    posicional."""
    if cutoff is None or df is None or df.empty:
        return df
    return df[df.index >= cutoff]
