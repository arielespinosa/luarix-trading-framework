"""Registro `type_id -> cuántas velas de historia necesita ese nodo antes de
producir un valor correcto` -- decisión explícita del usuario (ver el plan de
perf de backtesting): cada nodo pide EXACTAMENTE la cantidad que su propio
cálculo necesita (no un buffer plano para todos), para que backtest y
producción vean la misma historia y nunca difieran en resultado.

Los números de cada calculador no son estimados -- son una réplica exacta de
los `require_min_rows(...)` reales que ya usa `pandas_luarix` (ver
`smc/accessor.py`, `indicators/accessor.py`, `analysis/accessor.py`): el
mínimo de filas que la librería exige antes de lanzar `ValueError`. Un nodo
que no llega a ese mínimo hoy ya degrada con seguridad (los executors
capturan ese `ValueError` y devuelven "sin eventos", ver la revisión
nodo-a-nodo de Market Structure/SMC) -- este registro no cambia ese
comportamiento, solo evita que ocurra en el camino normal.

`config` puede traer un token `{{ $node[...] }}` sin resolver (params
`expression_toggle`) -- a esta altura (compilación, sin ningún tick/pasada
todavía) no hay forma de resolverlo, así que se trata igual que un valor
vacío: cae al mismo default documentado que el propio executor usaría."""

from __future__ import annotations

from typing import Callable

# type_id -> callable(node, edges_by_target) -> int (velas de warm-up).
# `edges_by_target` (dict[int, list[WorkflowEdge]], ya select_related en
# source_node/target_node/su .type) es lo único que necesitan los pocos
# calculadores cuyos parámetros reales viven en un sub-nodo conectado
# (equal-high/low -> "algorithm", demand-zone -> "origin") en vez del
# `config` del propio nodo -- mismo patrón exacto que
# `smc.py::_connected_algorithm_subnode`/`zones.py::_connected_origin_subnode`,
# pero resuelto contra el grafo estático (sin `ExecutionState`, esto corre en
# tiempo de compilación).
_REGISTRY: dict[str, Callable[[object, dict], int]] = {}


def register_warmup(type_id: str):
    def decorator(fn: Callable[[object, dict], int]) -> Callable[[object, dict], int]:
        _REGISTRY[type_id] = fn
        return fn
    return decorator


def warmup_candles(node, edges_by_target: dict[int, list]) -> int:
    """0 (sin buffer) para cualquier `type_id` sin calculador registrado --
    no bloquea nada, simplemente ese nodo no aporta warm-up (la mayoría:
    nodos de lógica/ejecución/variables sin dependencia de historia)."""
    fn = _REGISTRY.get(node.type_id)
    if fn is None:
        return 0
    return fn(node, edges_by_target)


def _int(cfg: dict, key: str, default: int) -> int:
    raw = cfg.get(key)
    try:
        value = int(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _float(cfg: dict, key: str, default: float) -> float:
    raw = cfg.get(key)
    try:
        value = float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _connected_subnode(node, edges_by_target: dict, target_port: str):
    for edge in edges_by_target.get(node.pk, []):
        if edge.target_port == target_port and edge.source_node.type.node_kind == "subnode":
            return edge.source_node
    return None


# ---- Indicadores clásicos (indicators/accessor.py) ----


@register_warmup("bollinger-bands")
def _bollinger_bands_warmup(node, edges_by_target) -> int:
    return _int(node.config, "period", 20)


@register_warmup("ema")
def _ema_warmup(node, edges_by_target) -> int:
    return _int(node.config, "period", 20)


@register_warmup("rsi")
def _rsi_warmup(node, edges_by_target) -> int:
    return _int(node.config, "period", 14)


@register_warmup("atr")
def _atr_warmup(node, edges_by_target) -> int:
    return _int(node.config, "period", 14)


@register_warmup("stochastic")
def _stochastic_warmup(node, edges_by_target) -> int:
    return _int(node.config, "kPeriod", 14) + _int(node.config, "dPeriod", 3)


def _divergence_warmup(node, edges_by_target) -> int:
    length = _int(node.config, "length", 5)
    stochastic_length = _int(node.config, "stochastic_length", 14)
    stochastic_d_length = _int(node.config, "stochastic_d_length", 3)
    return max(length * 2 + 1, stochastic_length + stochastic_d_length)


register_warmup("bullish-divergence")(_divergence_warmup)
register_warmup("bearish-divergence")(_divergence_warmup)


# ---- Market Structure (workflows/execution/nodes/market_structure.py) ----


def _swing_lookback_warmup(node, edges_by_target) -> int:
    return _int(node.config, "lookback", 5) * 2 + 1


for _type_id in ("swing-high", "swing-low", "hh", "ll", "hl", "lh"):
    register_warmup(_type_id)(_swing_lookback_warmup)


@register_warmup("structure-trend")
def _structure_trend_warmup(node, edges_by_target) -> int:
    return _int(node.config, "length", 50) * 2 + 1


@register_warmup("expansion")
def _expansion_warmup(node, edges_by_target) -> int:
    return _int(node.config, "atr_period", 200) + 1


@register_warmup("consolidation")
def _consolidation_warmup(node, edges_by_target) -> int:
    window = _int(node.config, "window", 10)
    atr_period = _int(node.config, "atr_period", 200)
    return max(window, atr_period) + 1


# ---- SMC (workflows/execution/nodes/smc.py) ----


def _bos_choch_warmup(node, edges_by_target) -> int:
    return _int(node.config, "lookback", 50) * 2 + 1


register_warmup("bos")(_bos_choch_warmup)
register_warmup("choch")(_bos_choch_warmup)


def _order_block_warmup(node, edges_by_target) -> int:
    lookback = _int(node.config, "lookback", 50)
    atr_period = _int(node.config, "atr_period", 200)
    return max(lookback * 2 + 1, atr_period + 1)


register_warmup("bullish-ob")(_order_block_warmup)
register_warmup("bearish-ob")(_order_block_warmup)


@register_warmup("liquidity-sweep")
def _liquidity_sweep_warmup(node, edges_by_target) -> int:
    # Conservador a propósito: `liquidity_sweep` corre swing_high/low
    # (length*2+1) Y, salvo que `levels="swings"` lo excluya, equal_high/low
    # con method=atr_pivot (atr_period+1) por debajo -- sin desambiguar por
    # `levels`/`method` acá, tomar el máximo de ambos nunca queda corto.
    lookback = _int(node.config, "lookback", 50)
    atr_period = _int(node.config, "atr_period", 200)
    return max(lookback * 2 + 1, atr_period + 1)


def _fair_value_gaps_warmup(node, edges_by_target) -> int:
    min_gap_atr_multiple = _float(node.config, "min_gap_atr_multiple", 0.0)
    if min_gap_atr_multiple <= 0:
        return 3
    atr_period = _int(node.config, "atr_period", 200)
    return max(3, atr_period + 1)


register_warmup("fvg-bullish")(_fair_value_gaps_warmup)
register_warmup("fvg-bearish")(_fair_value_gaps_warmup)


_ALGORITHM_WARMUP_BY_SUBNODE_TYPE: dict[str, Callable[[dict], int]] = {
    "equal-level-atr-pivot": lambda cfg: max(
        _int(cfg, "lookback", 3) * 2 + 1, _int(cfg, "atr_period", 200) + 1
    ),
    "equal-level-price-proximity": lambda cfg: _int(cfg, "lookback", 5) * 2 + 1,
}


def _equal_high_low_warmup(node, edges_by_target) -> int:
    subnode = _connected_subnode(node, edges_by_target, "algorithm")
    if subnode is None:
        return 0
    formula = _ALGORITHM_WARMUP_BY_SUBNODE_TYPE.get(subnode.type_id)
    return formula(subnode.config) if formula else 0


register_warmup("equal-high")(_equal_high_low_warmup)
register_warmup("equal-low")(_equal_high_low_warmup)


# ---- Zones (workflows/execution/nodes/zones.py) ----


@register_warmup("demand-zone")
def _demand_zone_warmup(node, edges_by_target) -> int:
    subnode = _connected_subnode(node, edges_by_target, "origin")
    if subnode is None or subnode.type_id != "demand-zone-origin-fractal":
        return 0
    return _int(subnode.config, "length", 5) * 2 + 1
