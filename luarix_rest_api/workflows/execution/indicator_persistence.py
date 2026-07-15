"""Persiste en la app `indicators` los elementos SMC detectados en cada
pasada de un WorkflowNode en vivo. Se llama SOLO desde dispatch.py — nunca
desde runner.py/paper_runner.py (backtest): exclusión estructural (ver
docs/plans/bugs.md) — un backtest de meses generaría un volumen enorme de
filas para algo que no se pidió ahí.

`pandas_luarix` recalcula TODO el historial en cada pasada (no es
incremental) — cada handler deduplica contra lo ya persistido por timestamp
real (nunca por índice posicional, que cambia según cómo se reconstruya la
ventana) en vez de insertar ciego (ver `_sync`).

Los handlers de swing/bos/order-block/liquidity-sweep/fvg recomputan la
misma llamada que ya hizo el NodeExecutor correspondiente (mismos parámetros
leídos de node.config, mismo método de pandas_luarix) — más simple y barato
que reconstruir un DataFrame desde `NodeExecutionResult.output`, que ya viene
aplanado a JSON-seguro (fechas como string ISO). equal-high/equal-low son la
excepción: usan `result.groups` (la lista de DataFrames cruda), porque ahí sí
hace falta la agrupación de pares que `output` ya perdió."""

from __future__ import annotations

from core.choices import SourceChoices
from indicators.models import (
    DetectionRun,
    DetectionRunStatus,
    EqualLevel,
    FairValueGap,
    IndicatorGroup,
    LiquiditySweep,
    OrderBlock,
    Swing,
    StructureEvent,
)
from workflows.execution.types import ExecutionState
from workflows.models import WorkflowRun

_STRUCTURE_TYPE_MAP = {"BOS": "BOS", "CHOCH": "CHoCH"}

_SMC_TYPE_IDS = {
    "swing-high", "swing-low", "bos", "choch", "bullish-ob", "bearish-ob",
    "liquidity-sweep", "fvg-bullish", "fvg-bearish", "equal-high", "equal-low",
}


def persist_smc_elements(run: WorkflowRun, state: ExecutionState, owner) -> None:
    for node_pk, node in state.executed_nodes.items():
        type_id = node.type_id
        if type_id not in _SMC_TYPE_IDS:
            continue

        result = state.node_outputs.get(node_pk)
        if result is None or not result.output:
            continue

        detection_run = _get_or_create_detection_run(run, node, owner, state.tick.symbol, state.tick.timeframe)

        if type_id == "swing-high":
            _persist_swing_side(detection_run, node, state, owner, is_high=True)
        elif type_id == "swing-low":
            _persist_swing_side(detection_run, node, state, owner, is_high=False)
        elif type_id in ("bos", "choch"):
            _persist_structure_event(detection_run, node, state, owner)
        elif type_id in ("bullish-ob", "bearish-ob"):
            _persist_order_block(detection_run, node, state, owner)
        elif type_id == "liquidity-sweep":
            _persist_liquidity_sweep(detection_run, node, state, owner)
        elif type_id in ("fvg-bullish", "fvg-bearish"):
            _persist_fair_value_gap(detection_run, node, state, owner)
        elif type_id in ("equal-high", "equal-low"):
            _persist_equal_level(detection_run, node, state, owner, result.groups)


def _get_or_create_detection_run(run, node, owner, symbol, timeframe) -> DetectionRun:
    detection_run, _ = DetectionRun.objects.get_or_create(
        workflow_run=run, source_node=node,
        defaults={
            "owner": owner, "symbol": symbol, "timeframe": timeframe,
            "group": IndicatorGroup.SMC, "indicator_key": node.type_id,
            "config_snapshot": node.config, "status": DetectionRunStatus.RUNNING,
        },
    )
    return detection_run


def _sync(model, detection_run, identity_fields, mutable_fields, rows) -> None:
    """rows: list[dict] con todos los campos del modelo salvo `detection_run`
    (se agrega acá). Un SELECT + a lo sumo un bulk_create + un bulk_update,
    sin importar cuánta historia haya acumulada."""
    existing = {
        tuple(r[f] for f in identity_fields): r
        for r in model.objects.filter(detection_run=detection_run).values("pk", *identity_fields, *mutable_fields)
    }

    to_create, to_update = [], []
    for row in rows:
        key = tuple(row[f] for f in identity_fields)
        prev = existing.get(key)
        if prev is None:
            to_create.append(model(detection_run=detection_run, **row))
        elif mutable_fields:
            changed = {f: row[f] for f in mutable_fields if row[f] != prev[f]}
            if changed:
                to_update.append(model(pk=prev["pk"], **changed))

    if to_create:
        model.objects.bulk_create(to_create, ignore_conflicts=True)
    if to_update:
        model.objects.bulk_update(to_update, mutable_fields)


def _persist_swing_side(detection_run, node, state, owner, *, is_high) -> None:
    """Excluido de `_sync`: `previous_level`/`swing_type` dependen del swing
    anterior del MISMO lado — incluyendo swings nuevos dentro de esta misma
    pasada (ej. primera corrida sobre mucho historial de golpe) — por eso se
    procesa en orden cronológico con un cursor en memoria en vez de vía el
    dedup genérico."""
    length = int(node.config.get("lookback", 50))
    df = state.df.smc.swing_high(length=length) if is_high else state.df.smc.swing_low(length=length)
    if df.empty:
        return

    existing = {
        r["timestamp"]: r
        for r in Swing.objects.filter(detection_run=detection_run, is_high=is_high)
        .values("pk", "timestamp", "crossed", "level")
    }
    last = max(existing.values(), key=lambda r: r["timestamp"]) if existing else None
    last_level = last["level"] if last else None

    to_create, to_update = [], []
    for _, row in df.sort_values("date").iterrows():
        timestamp = row["date"]
        level = float(row["high"] if is_high else row["low"])
        prev_persisted = existing.get(timestamp)

        if prev_persisted is None:
            if last_level is None:
                previous_level, swing_type = None, None
            else:
                previous_level = last_level
                if is_high:
                    swing_type = "HH" if level > previous_level else "LH"
                else:
                    swing_type = "HL" if level > previous_level else "LL"
            to_create.append(Swing(
                detection_run=detection_run, owner=owner, symbol=state.tick.symbol, timeframe=state.tick.timeframe,
                source=SourceChoices.DETECTED, level=level, previous_level=previous_level,
                crossed=bool(row["mitigated"]), bar_index=int(row.name), timestamp=timestamp,
                swing_type=swing_type, is_high=is_high,
            ))
            last_level = level  # el próximo swing nuevo del mismo lado, en esta misma pasada, ve este como "anterior"
        else:
            crossed = bool(row["mitigated"])
            if crossed != prev_persisted["crossed"]:
                to_update.append(Swing(pk=prev_persisted["pk"], crossed=crossed))

    if to_create:
        Swing.objects.bulk_create(to_create, ignore_conflicts=True)
    if to_update:
        Swing.objects.bulk_update(to_update, ["crossed"])


def _persist_structure_event(detection_run, node, state, owner) -> None:
    df = state.df.smc.bos_choch()
    if df.empty:
        return
    target_type = "BOS" if node.type_id == "bos" else "CHOCH"
    df = df[df["structure_type"] == target_type]
    if df.empty:
        return

    rows = [
        {
            "owner": owner, "symbol": state.tick.symbol, "timeframe": state.tick.timeframe,
            "source": SourceChoices.DETECTED,
            "structure": _STRUCTURE_TYPE_MAP[row["structure_type"]],
            "direction": int(row["direction"]),
            "broken_index": int(row.name),
            "broken_price": float(row["close"]),
            "broken_time": row["date"],
            "internal": False,
        }
        for _, row in df.iterrows()
    ]
    _sync(StructureEvent, detection_run, ("broken_time", "direction"), [], rows)


def _persist_order_block(detection_run, node, state, owner) -> None:
    is_bullish = node.type_id == "bullish-ob"
    df = state.df.smc.bullish_order_block() if is_bullish else state.df.smc.bearish_order_block()
    if df.empty:
        return

    rows = [
        {
            "owner": owner, "symbol": state.tick.symbol, "timeframe": state.tick.timeframe,
            "source": SourceChoices.DETECTED,
            "top": float(row["top"]), "bottom": float(row["bottom"]),
            "timestamp": row["date"], "bar_index": int(row.name),
            "direction": 1 if is_bullish else -1, "mitigated": bool(row["mitigated"]),
        }
        for _, row in df.iterrows()
    ]
    _sync(OrderBlock, detection_run, ("timestamp",), ["mitigated"], rows)


def _persist_liquidity_sweep(detection_run, node, state, owner) -> None:
    df = state.df.smc.liquidity_sweep()
    if df.empty:
        return

    rows = [
        {
            "owner": owner, "symbol": state.tick.symbol, "timeframe": state.tick.timeframe,
            "source": SourceChoices.DETECTED,
            "swept_level": float(row["swept_level"]), "swept_level_type": row["swept_level_type"],
            "direction": int(row["direction"]), "bar_index": int(row.name), "timestamp": row["date"],
        }
        for _, row in df.iterrows()
    ]
    _sync(LiquiditySweep, detection_run, ("timestamp", "direction", "swept_level_type"), [], rows)


def _persist_fair_value_gap(detection_run, node, state, owner) -> None:
    df = state.df.smc.fair_value_gaps()
    if df.empty:
        return
    target_direction = 1 if node.type_id == "fvg-bullish" else -1
    df = df[df["direction"] == target_direction]
    if df.empty:
        return

    rows = []
    for _, row in df.iterrows():
        right_index = int(row.name)
        left_index = right_index - 2
        left_time = state.df.loc[left_index, "date"]
        rows.append({
            "owner": owner, "symbol": state.tick.symbol, "timeframe": state.tick.timeframe,
            "source": SourceChoices.DETECTED,
            "top": float(row["top"]), "bottom": float(row["bottom"]), "direction": int(row["direction"]),
            "left_index": left_index, "right_index": right_index,
            "filled": bool(row["filled"]), "left_time": left_time,
        })
    _sync(FairValueGap, detection_run, ("left_time", "direction"), ["filled"], rows)


def _persist_equal_level(detection_run, node, state, owner, groups) -> None:
    if not groups:
        return
    is_high = node.type_id == "equal-high"
    price_col = "high" if is_high else "low"

    rows = []
    for group in groups:
        first_row = group.iloc[0]
        second_row = group.iloc[-1]
        rows.append({
            "owner": owner, "symbol": state.tick.symbol, "timeframe": state.tick.timeframe,
            "source": SourceChoices.DETECTED,
            "first_index": int(group.index[0]), "second_index": int(group.index[-1]),
            "price": float(group[price_col].mean()), "bullish": not is_high,
            "first_time": first_row["date"], "second_time": second_row["date"],
            "mitigated": bool(group["mitigated"].iloc[0]),
        })
    _sync(EqualLevel, detection_run, ("first_time", "second_time"), ["mitigated"], rows)
