"""Time-travel simulation for the `paperbroker` sub-node -- lets an On
Candle node "go back in time" and test/operate forward from a chosen past
`start_date` instead of always starting from `now()`, WITHOUT being
backtesting: no `BacktestRun`/`Trade`/`TradeEvent` records, same
`WorkflowRun`/`NodeExecutionLog` that regular builder Execute/Execute
Cascade already use (see `workflows/viewsets/node_execution.py`), just fed
a simulated "now" and a persistent execution broker instead of a disposable
one. Lives in the execution layer (not the viewset) so `lifecycle.py::stop()`
can clean it up without a backwards viewset->execution import.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
from app.brokers.paper import PaperBroker

from core.choices import TIMEFRAME_PANDAS_FREQ
from workflows.execution.context_ns import internal_ns

# A PaperBroker execution engine per WorkflowRun, kept alive for as long as
# `run` itself persists (i.e. until `stop()` -- see `discard_test_broker`
# below) -- so simulated fills/OCO placed by one Execute click on a
# `paperbroker`-fed On Candle are still there on the NEXT click, instead of
# vanishing because a fresh, disposable `PaperBroker()` was created every
# time. Same problem/solution as `dispatch.py`'s `_live_paper_brokers` (a
# real LIVE deployment), just keyed by `run.pk` (a draft's `active_run`)
# instead of `graph.pk` (a LIVE graph).
_test_brokers: dict[int, PaperBroker] = {}


def discard_test_broker(run_id: int) -> None:
    """Called by `lifecycle.py::stop()` -- the next round of manual node
    testing starts with a fresh `active_run`, so any leftover simulated
    broker state for the OLD run must not leak into it."""
    _test_brokers.pop(run_id, None)


def execution_broker_for(run, initial_balance) -> PaperBroker:
    """The persistent PaperBroker for this run's paperbroker simulation --
    created on first use, reused on every subsequent Execute click."""
    broker = _test_brokers.get(run.pk)
    if broker is None:
        broker = PaperBroker(initial_balance=initial_balance)
        _test_brokers[run.pk] = broker
    return broker


def sim_time(run, start_date_str: str, timeframe: str) -> dt.datetime:
    """The `paperbroker` sub-node's simulated "now" -- seeded at midnight on
    its `start_date`, advancing by exactly one candle (`timeframe`) on each
    subsequent Execute click (n8n-style step-through, not an automatic
    loop). Stored in `run.context_data["_internal"]` (via `internal_ns`,
    same namespace `paper_runner.py` uses for its own bookkeeping) so it
    survives between clicks -- same persistence model as the rest of
    draft-mode context; the caller (`node_execution.py`) is responsible for
    actually saving `run` (it piggybacks on `WorkflowEngine.execute()`'s own
    unconditional `context_data` save at the end of the request). If the
    user picks a DIFFERENT `start_date` than the one the cursor was last
    seeded from, the clock (and any simulated broker state for this run)
    resets -- changing the date means "restart the simulation from there",
    not "keep advancing from wherever it was"."""
    ns = internal_ns(run.context_data)
    cursor_state = ns.get("paperbroker_cursor")
    if cursor_state is None or cursor_state.get("start_date") != start_date_str:
        cursor = dt.datetime.fromisoformat(start_date_str).replace(tzinfo=dt.timezone.utc)
        discard_test_broker(run.pk)
    else:
        step = pd.Timedelta(TIMEFRAME_PANDAS_FREQ[timeframe])
        cursor = dt.datetime.fromisoformat(cursor_state["time"]) + step
    ns["paperbroker_cursor"] = {"start_date": start_date_str, "time": cursor.isoformat()}
    return cursor
