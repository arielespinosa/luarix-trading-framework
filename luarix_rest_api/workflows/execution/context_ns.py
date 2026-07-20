"""Small helper for the engine-internal sub-namespace of `WorkflowRun.context_data`.

`context_data` is shared by three unrelated concerns (see plan): detector
output (`context_data["detectors"]`, written by `engine.py`), user variables
(`context_data["variables"]`, written by `nodes/variables.py`), and order/
trade bookkeeping used internally by the backtest engine and a few execution
nodes (`context_data["_internal"]`) -- this module only concerns the last one,
so every internal key lives in one place instead of colliding with the other
two namespaces or leaking into the read-only API/UI surface.
"""


def internal_ns(context_data: dict) -> dict:
    return context_data.setdefault("_internal", {})
