import pandas as pd

from workflows.execution.types import ExecutionState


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
    nadie lo haya pedido -- fuera de alcance para este cambio."""
    backtest_run = state.run.backtest_runs.first()
    if backtest_run is not None and backtest_run.data_source_account.broker_id != "PAPER":
        return backtest_run.data_source_account.broker_id.lower()
    graph = state.run.graph
    if graph.data_broker_account is not None:
        return graph.data_broker_account.broker_id.lower()
    return None


def resolve_df(node, state: ExecutionState, default_timeframe: str | None = None) -> pd.DataFrame:
    """Si `node.config["timeframe"]` está seteado (o se pasa
    `default_timeframe` para nodos que SIEMPRE necesitan un timeframe
    superior, ej. semester-range/yearly-range) y difiere del timeframe del
    trigger, trae esa ventana directo de `marketdata.services.get_history()`
    (mismo patrón que ya usa `PaperBacktestRunner`, sin `ensure_coverage` --
    asume datos ya cacheados, igual que la ventana del propio trigger) en vez
    de usar `state.df`. Patrón "multi-timeframe ya posible hoy" documentado
    en Fase 5 -- este helper es su primera implementación real: permite que
    CUALQUIER nodo lea una estructura de un timeframe superior (ej. diario,
    para un trigger a 4h) sin cambios al motor de ejecución."""
    timeframe = node.config.get("timeframe") or default_timeframe
    if not timeframe:
        return state.df

    strategy = state.run.graph.strategy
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
    cache_key = (strategy.symbol_id, timeframe, state.tick.open_time.date())
    if cache_key in cache:
        return cache[cache_key]

    from marketdata.services import get_history

    backtest_run = state.run.backtest_runs.first()
    provider = None
    if backtest_run is not None and backtest_run.data_source_account.broker_id != "PAPER":
        provider = backtest_run.data_source_account.broker_id.lower()

    start = state.tick.open_time - pd.Timedelta(days=730)  # ventana amplia, suficiente para ATR/estructura anual
    df = get_history(strategy.symbol_id, timeframe, start, state.tick.open_time, provider=provider)
    df = df.set_index("date", drop=False) if "date" in df.columns and df.index.name != "date" else df
    cache[cache_key] = df
    return df


def upstream_output_by_type(node, state: ExecutionState, type_ids: tuple[str, ...]):
    """Busca, entre los nodos conectados a la entrada, el output del primer
    upstream cuyo `type_id` esté en `type_ids` -- desambigua por TIPO de
    nodo, no por forma del output (los registros de order-block/swing-high/
    swing-low comparten columnas OHLC nativas como "low"/"high", así que
    "¿tiene la clave 'low'?" no alcanza para saber cuál es cuál). Usado por
    nodos que necesitan la ESTRUCTURA de un Order Block/swing/indicador
    corriente arriba (ej. la fórmula real de SL con ATR), no solo si
    disparó o no (a diferencia de `_upstream_triggered`)."""
    for edge in node.incoming_edges.all():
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


def find_entry_order_ids(state: ExecutionState) -> list[str]:
    """Todos los `exchange_order_id`/`order_ids` que cualquier nodo YA
    ejecutado en esta pasada produjo -- mismo patrón genérico (no
    hardcodeado por type_id) que `PaperBacktestRunner._track_entry_nodes`,
    pero disponible DENTRO de la misma pasada: le permite a stop-loss/
    take-profit crear la fila PENDING de `Trade` (modo independiente) apenas
    la entrada se coloca, sin esperar a que llene."""
    order_ids: list[str] = []
    for result in state.node_outputs.values():
        if not isinstance(result.output, dict):
            continue
        if result.output.get("exchange_order_id"):
            order_ids.append(str(result.output["exchange_order_id"]))
        for order_id in result.output.get("order_ids", []):
            order_ids.append(str(order_id))
    return order_ids


def upstream_value(node, state: ExecutionState):
    """El valor conectado a la (primera) entrada de `node` -- el motor ya
    ejecutó ese nodo antes (orden topológico), su resultado está en
    `state.node_outputs`. Genérico sobre cualquier nodo de un solo puerto de
    entrada (Set/Get Variable, los de Debug) -- a diferencia de
    `upstream_output_by_type`, no desambigua por tipo, toma el primer
    upstream con resultado."""
    for edge in node.incoming_edges.all():
        upstream = state.node_outputs.get(edge.source_node_id)
        if upstream is not None:
            return upstream.output
    return None


def _upstream_triggered(node, state: ExecutionState) -> bool:
    """El motor no poda el sub-grafo según resultados condicionales (sin
    if/switch reales) — los nodos de ejecución/gate se auto-gatillan mirando
    si el nodo conectado a su entrada produjo algo accionable (ver plan,
    sección "Alcance explícito"). OR, no AND: dispara si CUALQUIER upstream
    fue truthy — por eso un gate de riesgo debe ir EN SERIE, no en paralelo."""
    for edge in node.incoming_edges.all():
        upstream = state.node_outputs.get(edge.source_node_id)
        if upstream is not None and upstream.output:
            return True
    return False


# Tipos de nodo cuyo output es una referencia de ESTRUCTURA (order block,
# swing, atr, bandas), no una señal de disparo -- casi siempre truthy
# (lista/dict no vacío) independientemente de si la señal real ocurrió.
_STRUCTURE_DATA_TYPES = ("bullish-ob", "bearish-ob", "swing-high", "swing-low", "atr", "bollinger-bands")


def gate_triggered(node, state: ExecutionState) -> bool:
    """Como `_upstream_triggered`, pero ignora los edges cuyo upstream es un
    nodo de referencia de estructura (`_STRUCTURE_DATA_TYPES`). Necesario en
    nodos que ADEMÁS de su gate de disparo reciben edges de estructura (ej.
    `tranche-entry`/`stop-loss` con `type="structure_atr"` leen un
    `bullish-ob`/`swing-low`/`atr` corriente arriba para la fórmula real de
    SL) -- esos outputs son casi siempre truthy (lista/dict no vacío) sin
    relación con si la señal de entrada disparó, y `_upstream_triggered`
    (OR ciego) los confundiría con el gate real."""
    for edge in node.incoming_edges.all():
        source_node = state.executed_nodes.get(edge.source_node_id)
        if source_node is not None and source_node.type_id in _STRUCTURE_DATA_TYPES:
            continue
        upstream = state.node_outputs.get(edge.source_node_id)
        if upstream is not None and upstream.output:
            return True
    return False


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
