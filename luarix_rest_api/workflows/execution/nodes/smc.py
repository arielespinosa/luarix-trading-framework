import pandas_luarix  # noqa: F401  (import registra el accessor df.smc)

from pandas_luarix._core.enums import EqualLevelMethod
from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import filter_recent, groups_near_price, incoming_edges, recent_cutoff
from workflows.execution.nodes._shared import records as _records
from workflows.execution.nodes._shared import resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _resolve_template(raw, node, state):
    """Resuelve un token `{{ $node[...] }}` si `raw` es un string que lo
    contiene -- usado por todo param `expression_toggle` de este módulo. Un
    valor NO-string (ej. `lookback` como número real, escrito por el widget
    tipado en modo Fixed) pasa sin tocar. Un token que no resuelve (nodo
    desconectado) degrada a `None` en vez de devolver el texto crudo
    `{{ ... }}` (mismo criterio que el resto del retrofit)."""
    if not isinstance(raw, str) or "{{" not in raw:
        return raw
    resolved = resolve_node_template(raw, node, state)
    if isinstance(resolved, str) and "{{" in resolved:
        return None
    return resolved

# Sub-nodo "Algorithm" conectado (n8n-style, requerido, mismo patrón que
# Demand Zone -> "Origin") -> qué método del accessor corre. Extensibilidad
# a futuro: un tercer/cuarto tipo de sub-nodo se agrega acá + un nuevo
# método/branch en pandas_luarix, sin tocar el executor de equal-high/low.
_ALGORITHM_TYPE_TO_METHOD = {
    "equal-level-atr-pivot": EqualLevelMethod.ATR_PIVOT,
    # El nombre del enum (PCT_RANGE) quedó desactualizado -- el algoritmo de
    # atrás ya no es un rango porcentual ingenuo, ver
    # pandas_luarix/_core/equal_levels.py::detect_equal_levels_price_proximity.
    "equal-level-price-proximity": EqualLevelMethod.PCT_RANGE,
}


def _connected_algorithm_subnode(node, state):
    edge = next((e for e in incoming_edges(node, state) if e.target_port == "algorithm"), None)
    if edge is None or edge.source_node.type.node_kind != "subnode":
        return None
    return edge.source_node


def _safe_int(raw, default: int | None) -> int | None:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _safe_float(raw, default: float) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _resolve_bool(raw, node, state, default: bool = False) -> bool:
    """Igual que `_resolve_template`, pero para params `switch` con
    `expression_toggle` (ej. `bos.confluence_filter`) -- en modo Fixed el
    widget escribe un booleano real, pasa sin tocar; en modo Expression, un
    token resuelto a string "true"/"false" también se interpreta."""
    resolved = _resolve_template(raw, node, state)
    if isinstance(resolved, bool):
        return resolved
    if isinstance(resolved, str):
        return resolved.strip().lower() == "true"
    return default


def _equal_side_groups(node, state: ExecutionState, is_high: bool) -> list:
    """Corre el algoritmo de equal-high/low que decida el sub-nodo
    "Algorithm" conectado -- cada tipo trae sus propios parámetros en su
    propio `.config`, leídos acá directamente (mismo patrón que
    `zones.py::DemandZoneExecutor` lee su sub-nodo "Origin").

    Lista vacía (nunca crashea) para: sin sub-nodo conectado o de tipo no
    reconocido (el validador ya exige uno antes de LIVE -- `is_subnode_slot`
    + `required` en el catálogo -- esto es solo la guarda de un draft/
    Execute sin desplegar), sin velas disponibles (`resolve_df` -> `None`),
    o historia insuficiente para el `lookback`/`atr_period` pedidos
    (`ValueError` de la librería)."""
    subnode = _connected_algorithm_subnode(node, state)
    if subnode is None:
        return []
    method = _ALGORITHM_TYPE_TO_METHOD.get(subnode.type_id)
    if method is None:
        return []

    df = resolve_df(node, state)
    if df is None:
        return []

    cfg = subnode.config
    default_lookback = 3 if method is EqualLevelMethod.ATR_PIVOT else 5
    lookback = max(1, _safe_int(cfg.get("lookback") or default_lookback, default_lookback))
    include_mitigated = _resolve_bool(node.config.get("include_mitigated", False), node, state)

    kwargs = {"length": lookback, "method": method, "include_mitigated": include_mitigated}
    if method is EqualLevelMethod.ATR_PIVOT:
        kwargs["atr_period"] = max(1, _safe_int(cfg.get("atr_period") or 200, 200))
        kwargs["equal_threshold"] = max(1e-9, _safe_float(cfg.get("equal_threshold") or 0.1, 0.1))
    else:
        tolerance_pct = max(1e-9, _safe_float(cfg.get("tolerance_pct") or 0.3, 0.3))
        kwargs["tolerance_pct"] = tolerance_pct / 100
        raw_window = cfg.get("search_window")
        # Vacío (o no numérico) = sin ventana = busca en todo el histórico
        # disponible, no un default arbitrario -- ver el param en el catálogo.
        kwargs["search_window"] = None if raw_window in (None, "") else _safe_int(raw_window, None)

    method_fn = df.smc.equal_high if is_high else df.smc.equal_low
    try:
        return method_fn(**kwargs)
    except ValueError:
        return []


@register_executor
class EqualHighExecutor(NodeExecutor):
    type_key = "equal-high"
    context_key = "equal_levels"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # SIN filtro de recencia, igual que los Order Blocks: un nivel de
        # máximos iguales es liquidez que sigue ahí hasta que alguien la
        # barre, no un evento que caduca -- y cuanto más antiguo sin barrer,
        # más liquidez acumulada, o sea MÁS relevante. Lo que sí lo invalida
        # es la mitigación (`include_mitigated`, ahora un param real del
        # nodo -- ver `_equal_side_groups`).
        groups = _equal_side_groups(node, state, is_high=True)
        # `groups` entero -> el chart (vía indicator_persistence), para que se
        # sigan dibujando todos los niveles. Solo el `output` -- lo que puntúa
        # en el Weighted Score -- se recorta a la liquidez cercana al precio.
        output = [
            record
            for group in groups_near_price(groups, "high", state, node)
            for record in _records(group)
        ]
        return NodeExecutionResult(output=output, context_key=self.context_key, groups=groups)


@register_executor
class EqualLowExecutor(NodeExecutor):
    type_key = "equal-low"
    context_key = "equal_levels"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # Sin filtro de recencia y con filtro de cercanía al precio — mismo
        # criterio que EqualHighExecutor, sobre la columna `low`.
        groups = _equal_side_groups(node, state, is_high=False)
        output = [
            record
            for group in groups_near_price(groups, "low", state, node)
            for record in _records(group)
        ]
        return NodeExecutionResult(output=output, context_key=self.context_key, groups=groups)


def _with_mid(recs: list[dict]) -> list[dict]:
    """Agrega `mid` = punto medio entre `top` y `bottom` a cada Order Block.

    El accessor solo devuelve los dos bordes, pero la estrategia entra DENTRO
    de la zona, no en su borde (`create_entries` del framework reparte los
    tramos en top / mid / bottom). Sin esta clave no había forma de apuntar a
    la mitad desde el campo `price` de un Limit Order, porque las expresiones
    resuelven claves del output -- no hacen aritmética."""
    for record in recs:
        top, bottom = record.get("top"), record.get("bottom")
        if top is not None and bottom is not None:
            record["mid"] = (top + bottom) / 2
    return recs


def _order_block_df(node, state: ExecutionState, is_bullish: bool):
    """Corre `smc.bullish_order_block`/`bearish_order_block` con los 7
    parámetros reales del algoritmo (antes 2 los leía el executor sin que
    el catálogo los declarara, y los otros 5 ni siquiera se pasaban) --
    mismo patrón de guarda de crash que el resto del grupo: sin velas
    disponibles o historia insuficiente, ninguna zona detectada es la
    respuesta correcta, no un error."""
    df = resolve_df(node, state)
    if df is None:
        return None
    cfg = node.config
    length = max(1, _safe_int(_resolve_template(cfg.get("lookback"), node, state) or 50, 50))
    atr_period = max(1, _safe_int(_resolve_template(cfg.get("atr_period"), node, state) or 200, 200))
    high_vol_multiplier = max(
        1e-9, _safe_float(_resolve_template(cfg.get("high_vol_multiplier"), node, state) or 2.0, 2.0)
    )
    volatility_method = cfg.get("volatility_method") or "atr"
    ob_mitigation = cfg.get("ob_mitigation") or "high_low"
    confluence_filter = _resolve_bool(cfg.get("confluence_filter", False), node, state)
    include_mitigated = _resolve_bool(cfg.get("include_mitigated", False), node, state)

    method_fn = df.smc.bullish_order_block if is_bullish else df.smc.bearish_order_block
    try:
        return method_fn(
            length=length, atr_period=atr_period, high_vol_multiplier=high_vol_multiplier,
            volatility_method=volatility_method, ob_mitigation=ob_mitigation,
            confluence_filter=confluence_filter, include_mitigated=include_mitigated,
        )
    except ValueError:
        return None


@register_executor
class BullishOrderBlockExecutor(NodeExecutor):
    type_key = "bullish-ob"
    context_key = "order_blocks"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # SIN filtro de recencia, a diferencia de los detectores de eventos
        # (divergencias / liquidity sweep): un Order Block no es un evento que
        # caduca, es una zona que sigue vigente hasta que el precio la mitiga.
        # Preguntar "¿se formó en las últimas N velas?" descartaría zonas
        # perfectamente operables solo por ser antiguas. El criterio correcto
        # es "¿sigue activa?", y de eso ya se encarga `Include Mitigated`
        # (default false, ver `_order_block_df`): los mitigados no llegan acá.
        df = _order_block_df(node, state, is_bullish=True)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_with_mid(_records(df)), context_key=self.context_key)


@register_executor
class BearishOrderBlockExecutor(NodeExecutor):
    type_key = "bearish-ob"
    context_key = "order_blocks"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # Sin filtro de recencia — mismo motivo que en BullishOrderBlockExecutor.
        df = _order_block_df(node, state, is_bullish=False)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_with_mid(_records(df)), context_key=self.context_key)


@register_executor
class SwingHighExecutor(NodeExecutor):
    type_key = "swing-high"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # `or 5`, no default posicional de `.get` -- un `lookback` limpiado en
        # el frontend se guarda como `""`, no se borra la key (mismo patrón ya
        # corregido en `get-candles`/`if`). `max(1, ...)` blinda además contra
        # un valor no positivo (`check_positive_int` de la librería lo
        # rechazaría) sin necesitar una rama de error aparte -- 1 es el
        # lookback mínimo con sentido matemático. `5` (no `50`) para que
        # coincida con el default ya declarado en el catálogo y con
        # `HhExecutor`/`LlExecutor`, que llaman al mismo método -- antes este
        # fallback (50) solo se notaba si `lookback` faltaba, algo que nunca
        # pasa en el camino normal pero SÍ en los dos escenarios de abajo.
        length = max(1, _safe_int(_resolve_template(node.config.get("lookback"), node, state) or 5, 5))
        df = resolve_df(node, state)
        # `resolve_df` devuelve `None` (via `state.df`) en un "Execute"
        # standalone sin ningún trigger/candle-source conectado en esta
        # pasada -- antes crasheaba sin capturar (`'NoneType' object has no
        # attribute 'smc'`). Sin datos disponibles, "ningún swing detectado"
        # es la respuesta correcta, no un error -- mismo criterio que
        # `get-candles`: sin datos no es un fallo del sistema.
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.swing_high(length=length)
        except ValueError:
            # La librería exige `length*2+1` filas mínimas (`require_min_rows`)
            # -- un backtest recién arrancado o una ventana de `get-candles`
            # chica no alcanza ese mínimo. No es un error del grafo, es
            # simplemente "todavía no hay suficiente historia para confirmar
            # ningún swing" -- mismo criterio que arriba.
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class SwingLowExecutor(NodeExecutor):
    type_key = "swing-low"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = max(1, _safe_int(_resolve_template(node.config.get("lookback"), node, state) or 5, 5))
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.swing_low(length=length)
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


def _bos_choch_df(node, state: ExecutionState):
    """Corre `smc.bos_choch` una vez, compartido por `BosExecutor`/
    `ChochExecutor` -- cada uno filtra por su propio `structure_type` sobre
    el mismo resultado.

    Guarda de crash (mismo patrón que swing-high/low/equal-high/low): sin
    velas disponibles (`resolve_df` -> `None`) o historia insuficiente para
    el `lookback` pedido (`ValueError` de `require_min_rows`), "ningún
    evento" es la respuesta correcta, no un error."""
    df = resolve_df(node, state)
    if df is None:
        return None
    length = max(1, _safe_int(_resolve_template(node.config.get("lookback"), node, state) or 50, 50))
    confluence_filter = _resolve_bool(node.config.get("confluence_filter", False), node, state)
    try:
        return df.smc.bos_choch(length=length, confluence_filter=confluence_filter)
    except ValueError:
        return None


@register_executor
class BosExecutor(NodeExecutor):
    type_key = "bos"
    context_key = "structure_events"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = _bos_choch_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df[df["structure_type"] == "BOS"]), context_key=self.context_key)


@register_executor
class ChochExecutor(NodeExecutor):
    type_key = "choch"
    context_key = "structure_events"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = _bos_choch_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df[df["structure_type"] == "CHOCH"]), context_key=self.context_key)


@register_executor
class LiquiditySweepExecutor(NodeExecutor):
    type_key = "liquidity-sweep"
    context_key = "liquidity_sweeps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        source = resolve_df(node, state)
        if source is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)

        cfg = node.config
        length = max(1, _safe_int(_resolve_template(cfg.get("lookback"), node, state) or 50, 50))
        levels = cfg.get("levels") or "swings"
        method = cfg.get("method") or "atr_pivot"
        equal_threshold = max(1e-9, _safe_float(_resolve_template(cfg.get("equal_threshold"), node, state) or 0.1, 0.1))
        atr_period = max(1, _safe_int(_resolve_template(cfg.get("atr_period"), node, state) or 200, 200))
        tolerance_pct = max(1e-9, _safe_float(_resolve_template(cfg.get("tolerance_pct"), node, state) or 0.3, 0.3)) / 100
        max_confirmation_bars = max(
            1, _safe_int(_resolve_template(cfg.get("max_confirmation_bars"), node, state) or 50, 50)
        )

        try:
            df = source.smc.liquidity_sweep(
                length=length, levels=levels, method=method, equal_threshold=equal_threshold,
                atr_period=atr_period, tolerance_pct=tolerance_pct, max_confirmation_bars=max_confirmation_bars,
            )
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)

        return NodeExecutionResult(
            output=_records(filter_recent(df, recent_cutoff(source, node, state=state))),
            context_key=self.context_key,
        )


def _fair_value_gaps_df(node, state: ExecutionState):
    """Corre `smc.fair_value_gaps` con los 3 parámetros reales (antes
    ninguno se pasaba -- 100% hardcodeados/invisibles) y el mismo guard de
    crash que el resto del grupo."""
    df = resolve_df(node, state)
    if df is None:
        return None
    cfg = node.config
    min_gap_atr_multiple = max(
        0.0, _safe_float(_resolve_template(cfg.get("min_gap_atr_multiple"), node, state) or 0.0, 0.0)
    )
    atr_period = max(1, _safe_int(_resolve_template(cfg.get("atr_period"), node, state) or 200, 200))
    include_filled = _resolve_bool(cfg.get("include_filled", False), node, state)
    try:
        return df.smc.fair_value_gaps(
            min_gap_atr_multiple=min_gap_atr_multiple, atr_period=atr_period, include_filled=include_filled,
        )
    except ValueError:
        return None


@register_executor
class FvgBullishExecutor(NodeExecutor):
    type_key = "fvg-bullish"
    context_key = "fair_value_gaps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = _fair_value_gaps_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df[df["direction"] == 1]), context_key=self.context_key)


@register_executor
class FvgBearishExecutor(NodeExecutor):
    type_key = "fvg-bearish"
    context_key = "fair_value_gaps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = _fair_value_gaps_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df[df["direction"] == -1]), context_key=self.context_key)
