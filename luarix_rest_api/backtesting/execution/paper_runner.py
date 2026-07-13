from __future__ import annotations

import importlib.util
import sys
import time
from datetime import datetime, timezone as dt_timezone

from app.brokers.paper import PaperBroker
from app.core.models.market import Candle as FrameworkCandle
from app.core.models.signals import Side
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.utils import timezone

from backtesting.models import (
    BacktestRun,
    BacktestRunStatus,
    Trade,
    TradeDirectionChoices,
    TradeExitReasonChoices,
)
from marketdata.services import ensure_coverage, get_history
from workflows.execution.engine import WorkflowEngine
from workflows.execution.log_utils import curate_and_append_logs
from workflows.models import WorkflowRunMode


def _load_root_module(name: str, relative_path: str):
    """backtesting/stats.py del framework Python (raíz del repo) choca de
    nombre con esta app Django `backtesting` — sys.path siempre resuelve
    `import backtesting` a esta app (ver settings.py), así que el módulo del
    framework se carga por ruta de archivo explícita en vez de un import
    normal."""
    path = settings.BASE_DIR.parent / relative_path
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses necesita cls.__module__ resoluble en sys.modules
    spec.loader.exec_module(module)
    return module


BacktestStats = _load_root_module("_framework_backtesting_stats", "backtesting/stats.py").BacktestStats

PAUSE_POLL_SECONDS = 0.2


class PaperBacktestRunner:
    """Conecta WorkflowEngine (detección + contexto + ejecución) con
    PaperBroker (importado tal cual, sin tocarlo) y BacktestStats (framework
    Python, ya existente) para producir un BacktestRun completo. El loop de
    velas vive acá — NO se usa PaperBroker.start_simulation() — para poder
    chequear BacktestRun.status entre velas (pausa/resume real) y emitir
    progreso por WebSocket en cada una."""

    def __init__(self, backtest_run: BacktestRun):
        self.backtest_run = backtest_run
        self.graph = backtest_run.strategy.workflow_graph
        self.channel_layer = get_channel_layer()
        self.group_name = f"backtest_{backtest_run.pk}"
        self.stats = None
        self.broker: PaperBroker | None = None
        self.workflow_run = None

    def run(self) -> None:
        run = self.backtest_run
        ensure_coverage(run.data_source_account, run.symbol_id, run.timeframe, run.start_time, timezone.now())
        # PAPER no tiene una "fuente" real propia — significa "lo que ya esté
        # cacheado, venga de donde venga" (igual que ensure_coverage ya lo
        # trata especial). Pasar provider="paper" filtraría por una
        # partición que nunca existe (los datos reales están bajo
        # provider="binance" etc.), rompiendo el camino de backtest más común.
        provider = None
        if run.data_source_account.broker_id != "PAPER":
            provider = run.data_source_account.broker_id.lower()
        history_df = get_history(
            run.symbol_id, run.timeframe, run.start_time, timezone.now(),
            provider=provider,
        )

        self.broker = PaperBroker(initial_balance=run.initial_capital)
        self.broker.on_kline = lambda tick: None
        self.broker.on_execution_report = self._on_execution_report

        self.stats = BacktestStats(initial_capital=run.initial_capital, symbol=run.symbol_id, start_time=run.start_time)

        engine = WorkflowEngine(self.graph)
        self.workflow_run = engine.start_run(WorkflowRunMode.BACKTEST)
        trigger_nodes = [
            node for node in self.graph.nodes.filter(type_id="on-candle")
            if str(node.config.get("timeframe", "")).lower() == run.timeframe.lower()
        ]

        run.status = BacktestRunStatus.RUNNING
        run.workflow_run = self.workflow_run
        run.save(update_fields=["status", "workflow_run"])

        cancelled = False
        try:
            for i in range(len(history_df)):
                self._wait_while_paused()
                if self._is_cancelled():
                    cancelled = True
                    break

                row = history_df.iloc[i]
                self.broker.on_candle(symbol=run.symbol_id, interval=run.timeframe, tick=row)
                tick = FrameworkCandle.from_dataframe_row(symbol=run.symbol_id, timeframe=run.timeframe, row=row)
                window = history_df.iloc[: i + 1]

                for trigger in trigger_nodes:
                    engine.execute(self.workflow_run, trigger, tick, window, broker=self.broker)

                self.stats.update_capital(self.broker.get_balance()["USDT"], timestamp=tick.open_time)
                self._send_progress(tick)

            self.stats.finish()
            engine.finish_run(self.workflow_run)
            self._persist_results(cancelled=cancelled)
            self._build_and_save_logs()
            self._send_final_metrics()
        except Exception:
            run.status = BacktestRunStatus.FAILED
            run.save(update_fields=["status"])
            self._build_and_save_logs()
            raise

    # --- Pausa/resume real ---------------------------------------------------

    def _current_status(self) -> str:
        return BacktestRun.objects.values_list("status", flat=True).get(pk=self.backtest_run.pk)

    def _wait_while_paused(self) -> None:
        while self._current_status() == BacktestRunStatus.PAUSED:
            time.sleep(PAUSE_POLL_SECONDS)

    def _is_cancelled(self) -> bool:
        return self._current_status() == BacktestRunStatus.CANCELLED

    # --- Puente PaperBroker -> BacktestStats ----------------------------------

    def _on_execution_report(self, report: dict) -> None:
        """Traduce los execution reports de PaperBroker (formato Binance) a
        eventos de BacktestStats. El SL/TP real se coloca acá (no en los
        NodeExecutor) reaccionando al fill de la orden de ENTRADA, para no
        dejar la salida activa antes de tener posición abierta."""
        exec_type = report["x"]
        order_id = str(report["i"])
        oco_list_id = str(report["g"]) if report["g"] not in (-1, None) else None
        side = report["S"]
        order_type = report["o"]
        event_time = datetime.fromtimestamp(report["T"] / 1000, tz=dt_timezone.utc)

        if exec_type == "NEW" and oco_list_id is None:
            direction = "LONG" if side == "BUY" else "SHORT"
            self.stats.on_signal(entry_id=order_id, direction=direction, signal_time=event_time)
            return

        if exec_type != "TRADE":
            return

        fill_price = float(report["L"])
        qty = float(report["z"])

        if oco_list_id is None:
            direction = "LONG" if side == "BUY" else "SHORT"
            context = self.workflow_run.context_data
            sl_level = context.get("_pending_stop_loss")
            tp_level = context.get("_pending_take_profit")
            self.stats.on_fill(entry_id=order_id, fill_price=fill_price, tp_price=tp_level,
                                sl_price=sl_level, fill_time=event_time, quantity=qty, direction=direction)
            if sl_level is not None and tp_level is not None:
                closing_side = Side.SELL if side == "BUY" else Side.BUY
                new_oco_list_id, _, _ = self.broker.place_oco_order(
                    symbol=self.backtest_run.symbol_id, side=closing_side, quantity=qty,
                    take_profit_price=tp_level, stop_price=sl_level, stop_limit_price=sl_level,
                )
                context.setdefault("_oco_entry_map", {})[str(new_oco_list_id)] = order_id
                context.pop("_pending_stop_loss", None)
                context.pop("_pending_take_profit", None)
                self.workflow_run.save(update_fields=["context_data"])
        else:
            entry_id = self.workflow_run.context_data.get("_oco_entry_map", {}).get(oco_list_id)
            if not entry_id:
                return
            if order_type == "LIMIT":
                self.stats.on_tp_hit(entry_id=entry_id, exit_price=fill_price, exit_time=event_time)
            else:
                self.stats.on_sl_hit(entry_id=entry_id, exit_price=fill_price, exit_time=event_time)

    # --- WebSocket -------------------------------------------------------------

    def _send_progress(self, tick) -> None:
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_progress",
            "data": {
                "time": tick.open_time.isoformat(),
                "close": tick.close,
                "capital": self.stats.capital,
                "n_trades": self.stats.n_trades,
            },
        })

    def _send_final_metrics(self) -> None:
        if not self.channel_layer:
            return
        async_to_sync(self.channel_layer.group_send)(self.group_name, {
            "type": "backtest_complete",
            "data": self.stats.to_dict(),
        })

    # --- Log persistente y legible --------------------------------------------

    def _build_and_save_logs(self) -> None:
        """Se llama una sola vez, al final de la corrida (haya terminado
        bien, cancelada, o con una excepción — por eso se invoca desde ambos
        caminos de run()), porque un backtest tiene un final natural bien
        definido — a diferencia de una estrategia en vivo (ver
        workflows/execution/dispatch.py, que llama esto mismo por cada
        pasada en vez de al final)."""
        curate_and_append_logs(self.workflow_run, self.backtest_run, "logs")

    # --- Persistencia ----------------------------------------------------------

    def _persist_results(self, cancelled: bool = False) -> None:
        run = self.backtest_run
        stats = self.stats

        run.final_capital = stats.final_capital
        run.end_time = stats.end_time
        run.processing_time_seconds = stats.processing_time_seconds
        run.equity_curve = [[ts.isoformat(), cap] for ts, cap in stats.equity_curve]
        run.total_pnl = stats.total_pnl
        run.total_pnl_pct = stats.total_pnl_pct
        run.trade_pnl = stats._trade_pnl_sum
        run.total_fees = stats.total_fees_abs
        run.n_trades = stats.n_trades
        run.n_tp = stats.n_tp
        run.n_sl = stats.n_sl
        run.win_rate = stats.win_rate
        run.long_trades = stats.long_trades
        run.short_trades = stats.short_trades
        run.long_win_rate = stats.long_win_rate
        run.short_win_rate = stats.short_win_rate
        run.avg_win = stats.avg_win
        run.avg_loss = stats.avg_loss
        run.largest_win = stats.largest_win
        run.largest_loss = stats.largest_loss
        run.profit_factor = stats.profit_factor if stats.profit_factor != float("inf") else None
        run.expectancy = stats.expectancy
        run.avg_trade = stats.avg_trade
        run.max_consecutive_wins = stats.max_consecutive_wins
        run.max_consecutive_losses = stats.max_consecutive_losses
        run.best_run = stats.best_run
        run.worst_run = stats.worst_run
        run.longest_trade_duration = stats.longest_trade_duration
        run.trades_per_day = stats.trades_per_day
        run.avg_monthly_return = stats.avg_monthly_return
        run.apr = stats.apr
        run.max_drawdown = stats.max_drawdown
        run.max_drawdown_pct = stats.max_drawdown_pct
        run.status = BacktestRunStatus.CANCELLED if cancelled else BacktestRunStatus.COMPLETED
        run.save()

        for entry_id, rec in stats.trades.items():
            Trade.objects.update_or_create(
                backtest_run=run, entry_id=entry_id,
                defaults=dict(
                    direction=TradeDirectionChoices.LONG if rec.direction == "LONG" else TradeDirectionChoices.SHORT,
                    signal_time=rec.signal_time,
                    fill_time=rec.fill_time,
                    fill_price=rec.fill_price,
                    tp_price=rec.tp_price,
                    sl_price=rec.sl_price,
                    quantity=rec.quantity,
                    exit_time=rec.exit_time,
                    exit_price=rec.exit_price,
                    exit_reason=(
                        TradeExitReasonChoices.TP if rec.exit_reason == "TP"
                        else TradeExitReasonChoices.SL if rec.exit_reason == "SL" else None
                    ),
                    pnl=rec.pnl,
                    pnl_pct=rec.pnl_pct,
                    hold_duration=rec.hold_duration,
                ),
            )
