"""HH/LL/HL/LH: swing-high/swing-low filtered to just the rows that classify
as a Higher High / Lower Low / Higher Low / Lower High when compared to the
PREVIOUS same-side swing in this pass's window -- same comparison
`indicator_persistence.py::_persist_swing_side` already uses for persisted
Swing rows (this is a stateless per-pass recompute, not cross-run
persistence, same convention every other detector executor here follows).
HL/LH activados en la revisión nodo-a-nodo del grupo Market Structure --
mismo patrón exacto que HH/LL, solo cambia qué lado del swing se usa
(HL = swing LOW más alto que el anterior; LH = swing HIGH más bajo que el
anterior).

Trend: current structural trend direction as of the latest bar, derived
from `.smc.bos_choch()`'s last event."""

import pandas_luarix  # noqa: F401  (import registra el accessor df.smc)

from workflows.execution.base import NodeExecutor
from workflows.execution.expr_template import resolve_node_template
from workflows.execution.nodes._shared import json_safe, records as _records, resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _resolve_template(raw, node, state):
    """Resuelve un token `{{ $node[...] }}` si `raw` es un string que lo
    contiene -- usado por todo param `expression_toggle` de este módulo. Un
    valor NO-string (ej. un número real escrito por el widget tipado en
    modo Fixed) pasa sin tocar. Un token sin resolver degrada a `None`
    (mismo criterio que el resto del retrofit)."""
    if not isinstance(raw, str) or "{{" not in raw:
        return raw
    resolved = resolve_node_template(raw, node, state)
    if isinstance(resolved, str) and "{{" in resolved:
        return None
    return resolved


def _config_positive_int(node, key: str, default: int, state: ExecutionState | None = None) -> int:
    """Mismo criterio que `max(1, int(node.config.get(key) or default))` ya
    usado por lookback/length, pero tolerante también a texto no numérico
    (`"abc"`) -- nunca lanza, siempre cae al default. Resuelve un token
    `{{ $node[...] }}` primero cuando se pasa `state` (params
    `expression_toggle`)."""
    raw = node.config.get(key)
    if state is not None:
        raw = _resolve_template(raw, node, state)
    try:
        value = int(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        value = default
    return value if value > 0 else default


def _config_positive_float(node, key: str, default: float, state: ExecutionState | None = None) -> float:
    raw = node.config.get(key)
    if state is not None:
        raw = _resolve_template(raw, node, state)
    try:
        value = float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        value = default
    return value if value > 0 else default


def _filter_by_swing_classification(df, price_col: str, *, higher: bool):
    """`df` = swing_high()/swing_low() output, chronologically ordered. Keeps
    rows whose level is higher (HH) / lower (LL) than the PREVIOUS row's
    level -- the first row in the window has no previous same-side swing to
    compare against, so it's excluded (mirrors `_persist_swing_side` leaving
    `swing_type=None` for a side's first-ever persisted swing)."""
    if df.empty:
        return df
    levels = df[price_col].to_numpy()
    keep = [False] * len(levels)
    for i in range(1, len(levels)):
        keep[i] = levels[i] > levels[i - 1] if higher else levels[i] < levels[i - 1]
    return df[keep]


@register_executor
class HhExecutor(NodeExecutor):
    type_key = "hh"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # Mismos 3 blindajes que `SwingHighExecutor` (nodes/smc.py) -- ver la
        # revisión nodo-a-nodo del grupo Market Structure: `lookback=""` sin
        # capturar, `resolve_df` devolviendo `None` (Execute standalone sin
        # trigger), y menos de `length*2+1` filas disponibles crasheaban los
        # tres sin capturar antes de este fix.
        length = _config_positive_int(node, "lookback", 5, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.swing_high(length=length)
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        df = _filter_by_swing_classification(df, "high", higher=True)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class LlExecutor(NodeExecutor):
    type_key = "ll"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = _config_positive_int(node, "lookback", 5, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.swing_low(length=length)
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        df = _filter_by_swing_classification(df, "low", higher=False)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class HlExecutor(NodeExecutor):
    """Higher Low: swing low que es MÁS ALTO que el swing low anterior --
    mismos 3 blindajes que HH/LL, mismo helper de clasificación, solo cambia
    el lado (swing_low en vez de swing_high) y el sentido (higher=True en
    vez de False, porque acá "sube" significa que el VALLE fue más alto)."""

    type_key = "hl"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = _config_positive_int(node, "lookback", 5, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.swing_low(length=length)
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        df = _filter_by_swing_classification(df, "low", higher=True)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class LhExecutor(NodeExecutor):
    """Lower High: swing high que es MÁS BAJO que el swing high anterior --
    simétrico a HlExecutor (swing_high en vez de swing_low, higher=False)."""

    type_key = "lh"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = _config_positive_int(node, "lookback", 5, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.swing_high(length=length)
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        df = _filter_by_swing_classification(df, "high", higher=False)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


_RANGING_OUTPUT = {"direction": "ranging", "structure_type": None, "time": None}


@register_executor
class StructureTrendExecutor(NodeExecutor):
    type_key = "structure-trend"
    context_key = "structure_trend"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # Mismas guardas que swing-high/swing-low/hh/ll -- ver la revisión
        # nodo-a-nodo del grupo Market Structure. `length` (nuevo param,
        # antes hardcodeado a 50 vía el default del propio accessor) usa el
        # mismo `or 5`... no, `or 50` -- mismo default que ya tenía, blank =
        # comportamiento idéntico al de antes de este param.
        length = _config_positive_int(node, "length", 50, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=_RANGING_OUTPUT, context_key=self.context_key)
        try:
            df = df.smc.bos_choch(length=length)
        except ValueError:
            # Menos de `length*2+1` filas disponibles -- todavía no hay
            # suficiente historia para confirmar ningún evento de estructura,
            # no es un error del grafo (mismo criterio que swing-high/low).
            return NodeExecutionResult(output=_RANGING_OUTPUT, context_key=self.context_key)
        if df.empty:
            output = dict(_RANGING_OUTPUT)
        else:
            last = df.iloc[-1]
            output = {
                "direction": "bullish" if int(last["direction"]) == 1 else "bearish",
                "structure_type": last["structure_type"],
                "time": json_safe(last.name),
            }
        return NodeExecutionResult(output=output, context_key=self.context_key)


@register_executor
class ExpansionExecutor(NodeExecutor):
    """Velas cuyo rango (high-low) rompió muy por encima de la volatilidad
    normal (ATR de Wilder) -- ver la derivación matemática en la revisión
    nodo-a-nodo del grupo Market Structure: `pandas_luarix.smc.expansion()`
    reusa exactamente la misma comparación (`high_vol_bar`) que ya usa
    internamente el filtro de Order Blocks, ahora expuesta como su propio
    concepto. Sin librería nueva, sin indicador inventado desde cero."""

    type_key = "expansion"
    context_key = "volatility_regime"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        atr_period = _config_positive_int(node, "atr_period", 200, state)
        multiplier = _config_positive_float(node, "multiplier", 2.0, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.expansion(atr_period=atr_period, multiplier=multiplier)
        except ValueError:
            # Menos de `atr_period+1` filas -- todavía no hay suficiente
            # historia para calcular el ATR, no es un error del grafo.
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class ConsolidationExecutor(NodeExecutor):
    """Ventanas de `window` velas cuyo rango TOTAL se mantuvo contenido
    dentro de la volatilidad normal (mismo ATR que `Expansion`, medido sobre
    una ventana en vez de una sola vela) -- el concepto complementario de
    `Expansion`, misma base matemática."""

    type_key = "consolidation"
    context_key = "volatility_regime"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        window = _config_positive_int(node, "window", 10, state)
        atr_period = _config_positive_int(node, "atr_period", 200, state)
        multiplier = _config_positive_float(node, "multiplier", 1.0, state)
        df = resolve_df(node, state)
        if df is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        try:
            df = df.smc.consolidation(window=window, atr_period=atr_period, multiplier=multiplier)
        except ValueError:
            return NodeExecutionResult(output=[], context_key=self.context_key)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)
