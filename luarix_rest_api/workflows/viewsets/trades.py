from rest_framework import status as http_status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from workflows.execution import order_tracker
from workflows.models import WorkflowRunMode
from workflows.models.trade import Trade
from workflows.serializers.trade import StrategyTradeSerializer
from workflows.viewsets.mixins import StrategyScopedMixin

#-- Tope duro del `limit`. La tabla de Executions pagina de a 50 y el resumen
#-- pide 10; 200 es margen de sobra sin que un `?limit=100000` se traiga el
#-- historial entero de una estrategia vieja en una sola respuesta.
_MAX_LIMIT = 200
_DEFAULT_LIMIT = 50


def _int_param(request, name: str, default: int) -> int:
    raw = request.query_params.get(name)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


class StrategyTradesMixin(StrategyScopedMixin):
    """Lo que comparten el listado y el re-sync: de dónde salen las
    operaciones de una estrategia y cómo se sirven."""

    def _trades_payload(self, request, strategy) -> dict:
        limit = max(1, min(_int_param(request, "limit", _DEFAULT_LIMIT), _MAX_LIMIT))
        graph = getattr(strategy, "workflow_graph", None)

        # ¿Esta estrategia opera de verdad contra un exchange? Decide qué es
        # ruido y qué es señal en la lista de abajo, y la UI también lo usa
        # para rotular. Se resuelve por la MISMA escalera que usan los nodos
        # de orden, así que no puede desviarse de dónde acabaron yendo las
        # órdenes.
        real_account = None
        if graph is not None:
            try:
                real_account = order_tracker.real_broker_account_for_graph(graph)
            except Exception:
                real_account = None

        qs = (
            Trade.objects.filter(strategy=strategy)
            # El backtest queda FUERA por definición: sus operaciones son
            # virtuales y ya tienen su propia pantalla (`backtesting.Trade` +
            # el dashboard de la corrida). Acá solo interesa lo que tocó (o
            # pudo tocar) un broker.
            .exclude(workflow_run__run_mode=WorkflowRunMode.BACKTEST)
            .select_related("workflow_run", "entry_node")
            .prefetch_related("orders")
            .order_by("-created_at")
        )

        # `venue`: "real" | "paper" | "all". Por defecto ("auto") depende de
        # con qué opera la estrategia -- una que apunta a un exchange no
        # quiere ver mezcladas las órdenes del simulador (el `PaperBroker`
        # numera desde 1 y las suyas no existen en ningún lado), y una que
        # solo tiene PaperBroker no vería NADA si filtráramos por "real".
        venue = request.query_params.get("venue") or "auto"
        if venue == "auto":
            venue = "real" if real_account is not None else "all"
        if venue in ("real", "paper"):
            qs = qs.filter(metadata__venue=venue)

        trades = list(qs[:limit])
        return {
            "count": len(trades),
            "venue": venue,
            "broker": (
                {
                    "account_id": real_account.pk,
                    "provider": real_account.broker_id,
                    "label": real_account.name,
                    "testnet": real_account.testnet,
                }
                if real_account is not None
                else None
            ),
            "graph_status": graph.status if graph is not None else None,
            "results": StrategyTradeSerializer(trades, many=True).data,
        }


class StrategyTradesView(StrategyTradesMixin, APIView):
    """Las operaciones REALES de una estrategia -- las que colocó un nodo de
    orden contra un broker (o contra el `PaperBroker`, ver `venue`), NUNCA las
    de un backtest.

    Alimenta tres sitios del frontend con la misma fuente, que era el punto:
    la tabla completa de `/strategy/<id>/executions`, las últimas 10 del
    resumen `/strategy/<id>`, y el tab "Operations" del builder.

    Distinto de `WorkflowGraphOperationsView` (`lifecycle.py`), que sirve el
    snapshot JSON del `active_run` en vivo: ése solo existe mientras hay una
    corrida activa y se sobreescribe entero en cada vela. Este lee las filas
    persistidas de `Trade`, así que sobrevive a un stop, a un redeploy y al
    reinicio del worker.

    Query params: `limit` (default 50, tope 200) y `venue`
    (`auto`/`real`/`paper`/`all`)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        return Response(self._trades_payload(request, strategy))


class StrategyTradesResyncView(StrategyTradesMixin, APIView):
    """Le pregunta al broker REAL por cada orden que la BD todavía cree viva y
    refleja lo que conteste -- el botón "Re-sync broker".

    Existe porque la BD solo se entera de un cambio de estado si alguien
    pregunta: los brokers reales no empujan (Bitunix no tiene stream de
    usuario y el de Binance está apagado, ver `order_tracker`), y el único que
    preguntaba era el worker `run_live_market_feeds`, que solo mira grafos
    LIVE. Una orden colocada desde el builder y cancelada a mano en el
    exchange se quedaba en NEW para siempre.

    Devuelve tres cosas que NO se pueden confundir entre sí, porque
    confundirlas es lo que hacía inútil el botón:

    · `changes` -- una línea por cambio real, con símbolo, id de orden y qué
      pasó.
    · `errors` -- una línea por consulta que no se pudo hacer, con el motivo
      del broker. Con la IP del servidor fuera de la whitelist de Bitunix
      (`code=10004 Invalid IP`) fallan TODAS, y sin este campo el usuario veía
      un "el broker dice lo mismo que la base de datos" que era falso.
    · `checked` -- cuántas órdenes se llegaron a consultar, para distinguir
      "no había nada que consultar" de "consulté y estaba todo al día".

    Devuelve además el listado ya actualizado, para que la UI no tenga que
    encadenar una segunda petición."""

    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id):
        strategy = self._get_strategy(strategy_id)
        graph = getattr(strategy, "workflow_graph", None)
        if graph is None:
            return Response(
                {"errors": ["La estrategia todavía no tiene un grafo guardado, así que no colocó ninguna orden."]},
                status=http_status.HTTP_404_NOT_FOUND,
            )
        resultado = order_tracker.resync_strategy(strategy)
        return Response({**resultado, **self._trades_payload(request, strategy)})
