"""Demand Zone: an n8n-style parent node (mirrors On Candle+Broker exactly)
whose required bottom sub-node slot ("origin") supplies WHICH detected
level to anchor the zone to and how. Reads the connected origin sub-node's
`type_id` + `config` directly (unlike On Candle's Broker slot, which is
only resolved for connection setup elsewhere -- Demand Zone's executor
needs the origin's own params to actually COMPUTE something, so it reads
them here)."""

import pandas_luarix  # noqa: F401  (import registra el accessor df.smc)

from pandas_luarix._core.enums import ZoneOrigin
from workflows.execution.base import NodeExecutor
from workflows.execution.nodes._shared import incoming_edges, records as _records, resolve_df
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult

# type_id (WorkflowNode connected to the "origin" slot) -> ZoneOrigin. The
# extensibility seam for future origins (e.g. an Order-Block-anchored
# zone): add a new subnode type + a new entry here + a new ZoneOrigin
# member + a new branch in pandas_luarix's `_core/zones.py::build_zone`.
_ORIGIN_TYPE_TO_KIND = {
    "demand-zone-origin-fractal": ZoneOrigin.FRACTAL,
}


def _connected_origin_subnode(node, state):
    edge = next((e for e in incoming_edges(node, state) if e.target_port == "origin"), None)
    if edge is None or edge.source_node.type.node_kind != "subnode":
        return None
    return edge.source_node


@register_executor
class DemandZoneExecutor(NodeExecutor):
    type_key = "demand-zone"
    context_key = "demand_zones"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        origin_subnode = _connected_origin_subnode(node, state)
        if origin_subnode is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)

        origin_kind = _ORIGIN_TYPE_TO_KIND.get(origin_subnode.type_id)
        if origin_kind is None:
            return NodeExecutionResult(output=[], context_key=self.context_key)

        df = resolve_df(node, state).smc.demand_zone(
            origin=origin_kind,
            length=int(origin_subnode.config.get("length", 5)),
            side=origin_subnode.config.get("side", "support"),
            offset_pct=float(origin_subnode.config.get("offsetPercent", 0.5)),
        )
        return NodeExecutionResult(output=_records(df), context_key=self.context_key)
