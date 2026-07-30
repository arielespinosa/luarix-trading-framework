from rest_framework import serializers

from backtesting.execution.staleness import active_run_for_strategy
from backtesting.models import BacktestRun


class BacktestRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = BacktestRun
        fields = [
            "id", "strategy", "workflow_run", "data_source_account", "symbol", "timeframe",
            "initial_capital", "final_capital", "start_time", "end_time", "status", "progress_pct",
            "processing_time_seconds", "config_snapshot", "equity_curve", "logs",
            "total_pnl", "total_pnl_pct", "trade_pnl", "total_fees", "n_trades", "n_tp", "n_sl",
            "win_rate", "long_trades", "short_trades", "long_win_rate", "short_win_rate",
            "avg_win", "avg_loss", "largest_win", "largest_loss", "profit_factor", "expectancy",
            "avg_trade", "max_consecutive_wins", "max_consecutive_losses", "best_run", "worst_run",
            "longest_trade_duration", "trades_per_day", "avg_monthly_return", "apr",
            "max_drawdown", "max_drawdown_pct", "created_at", "updated_at",
        ]
        read_only_fields = [
            field for field in fields
            if field not in ("strategy", "data_source_account", "symbol", "timeframe", "initial_capital", "start_time")
        ]


class BacktestRunCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BacktestRun
        fields = ["strategy", "data_source_account", "symbol", "timeframe", "initial_capital", "start_time"]

    def validate(self, attrs):
        """El timeframe debe venir de un nodo `on-candle` REAL del grafo de
        la estrategia -- antes el frontend dejaba elegir cualquiera de una
        lista fija (`["1h","4h","1d"]`) sin relación con el grafo, y si no
        coincidía con el `on-candle` real, `PaperBacktestRunner.run()`
        filtraba `trigger_nodes` a una lista VACÍA (`config.timeframe ==
        run.timeframe`) y el backtest corría sin disparar nada, en
        silencio. Ahora se rechaza acá, con un error claro, antes de crear
        el run."""
        strategy = attrs["strategy"]
        timeframe = attrs["timeframe"]

        # Sin este chequeo, cada clic en "Start" encola OTRO backtest para la
        # misma estrategia aunque el anterior siga vivo -- con el worker de
        # Celery corriendo `--pool=solo` (una tarea a la vez), eso apila una
        # cola que deja cualquier lanzamiento nuevo mostrando "Compilando…"
        # sin avanzar, indistinguible en el cliente de una corrida realmente
        # colgada (incidente real que motivó esto). `active_run_for_strategy`
        # ya reapea (marca FAILED) cualquier candidato abandonado -- un
        # worker reiniciado a mitad de una corrida no debe bloquear para
        # siempre el lanzar una nueva.
        active_run = active_run_for_strategy(strategy)
        if active_run is not None:
            raise serializers.ValidationError({
                "strategy": (
                    f"Ya hay un backtest activo para esta estrategia (run #{active_run.pk}, "
                    f"estado: {active_run.status}). Cancélalo antes de lanzar uno nuevo."
                )
            })

        graph = getattr(strategy, "workflow_graph", None)
        on_candle_timeframes = set()
        if graph is not None:
            on_candle_timeframes = {
                tf for tf in graph.nodes.filter(type_id="on-candle").values_list("config__timeframe", flat=True) if tf
            }
        if timeframe not in on_candle_timeframes:
            found = ", ".join(sorted(on_candle_timeframes)) or "ninguno"
            raise serializers.ValidationError({
                "timeframe": (
                    f"\"{timeframe}\" no coincide con ningún nodo On Candle de esta estrategia "
                    f"(encontrados: {found})."
                )
            })

        # Mismo espíritu que el chequeo de timeframe de arriba, y por un
        # incidente real: se lanzó un backtest de BTCUSDT sobre una estrategia
        # de LTCUSDT. El resultado no fue un error sino algo peor -- las velas
        # eran de BTC, pero las órdenes llevaban el símbolo de la ESTRATEGIA
        # (`resolve_symbol` lee `strategy.symbol_id`), y `PaperBroker` no
        # comprueba el símbolo al llenar: rellenó órdenes de LTC con velas de
        # BTC. Encima, al precio del BTC la cantidad se redondeaba a cero, así
        # que el backtest "funcionó" sin operar nada.
        #
        # Un backtest opera el par de su estrategia. Que el campo exista es una
        # comodidad del formulario, no una elección real.
        symbol = attrs.get("symbol")
        if symbol is not None and strategy.symbol_id != getattr(symbol, "pk", symbol):
            raise serializers.ValidationError({
                "symbol": (
                    f"\"{getattr(symbol, 'pk', symbol)}\" no es el par de esta estrategia "
                    f"({strategy.symbol_id}). Un backtest solo puede correr sobre el par de su "
                    "estrategia -- cámbialo en los ajustes de la estrategia si quieres otro."
                )
            })
        return attrs
