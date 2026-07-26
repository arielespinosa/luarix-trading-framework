import pandas_luarix  # noqa: F401  (import registra el accessor df.smc)

from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import filter_recent, groups_near_price, recent_cutoff
from workflows.execution.nodes._shared import records as _records
from workflows.execution.nodes._shared import resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


@register_executor
class EqualHighExecutor(NodeExecutor):
    type_key = "equal-high"
    context_key = "equal_levels"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        # SIN filtro de recencia, igual que los Order Blocks: un nivel de
        # máximos iguales es liquidez que sigue ahí hasta que alguien la
        # barre, no un evento que caduca -- y cuanto más antiguo sin barrer,
        # más liquidez acumulada, o sea MÁS relevante. Lo que sí lo invalida
        # es la mitigación, y de eso ya se encarga `include_mitigated=False`
        # (default del accessor): descarta los grupos cuyo nivel ya fue
        # perforado por un cierre posterior (`_is_mitigated_after`).
        groups = resolve_df(node, state).smc.equal_high()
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
        groups = resolve_df(node, state).smc.equal_low()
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


@register_executor
class BullishOrderBlockExecutor(NodeExecutor):
    type_key = "bullish-ob"
    context_key = "order_blocks"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        atr_period = int(node.config.get("atr_period", 200))
        # SIN filtro de recencia, a diferencia de los detectores de eventos
        # (divergencias / liquidity sweep): un Order Block no es un evento que
        # caduca, es una zona que sigue vigente hasta que el precio la mitiga.
        # Preguntar "¿se formó en las últimas N velas?" descartaría zonas
        # perfectamente operables solo por ser antiguas. El criterio correcto
        # es "¿sigue activa?", y de eso ya se encarga `include_mitigated=False`
        # (default del accessor): los mitigados nunca llegan acá.
        df = resolve_df(node, state).smc.bullish_order_block(length=length, atr_period=atr_period)
        return NodeExecutionResult(output=_with_mid(_records(df)), context_key=self.context_key)


@register_executor
class BearishOrderBlockExecutor(NodeExecutor):
    type_key = "bearish-ob"
    context_key = "order_blocks"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        atr_period = int(node.config.get("atr_period", 200))
        # Sin filtro de recencia — mismo motivo que en BullishOrderBlockExecutor.
        df = resolve_df(node, state).smc.bearish_order_block(length=length, atr_period=atr_period)
        return NodeExecutionResult(output=_with_mid(_records(df)), context_key=self.context_key)


@register_executor
class SwingHighExecutor(NodeExecutor):
    type_key = "swing-high"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.swing_high(length=length)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class SwingLowExecutor(NodeExecutor):
    type_key = "swing-low"
    context_key = "swings"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.swing_low(length=length)
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)


@register_executor
class BosExecutor(NodeExecutor):
    type_key = "bos"
    context_key = "structure_events"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.bos_choch(length=length)
        return NodeExecutionResult(output=_records(df[df["structure_type"] == "BOS"]), context_key=self.context_key)


@register_executor
class ChochExecutor(NodeExecutor):
    type_key = "choch"
    context_key = "structure_events"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        length = int(node.config.get("lookback", 50))
        df = resolve_df(node, state).smc.bos_choch(length=length)
        return NodeExecutionResult(output=_records(df[df["structure_type"] == "CHOCH"]), context_key=self.context_key)


@register_executor
class LiquiditySweepExecutor(NodeExecutor):
    type_key = "liquidity-sweep"
    context_key = "liquidity_sweeps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        source = resolve_df(node, state)
        df = source.smc.liquidity_sweep()
        return NodeExecutionResult(
            output=_records(filter_recent(df, recent_cutoff(source, node))),
            context_key=self.context_key,
        )


@register_executor
class FvgBullishExecutor(NodeExecutor):
    type_key = "fvg-bullish"
    context_key = "fair_value_gaps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state).smc.fair_value_gaps()
        return NodeExecutionResult(output=_records(df[df["direction"] == 1]), context_key=self.context_key)


@register_executor
class FvgBearishExecutor(NodeExecutor):
    type_key = "fvg-bearish"
    context_key = "fair_value_gaps"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        df = resolve_df(node, state).smc.fair_value_gaps()
        return NodeExecutionResult(output=_records(df[df["direction"] == -1]), context_key=self.context_key)
