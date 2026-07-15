import pandas_luarix  # noqa: F401  (registra los accessors df.smc/df.indicators/df.analysis)
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from brokers.models import BrokerAccount
from indicators.compute import elements as viz
from indicators.compute.catalog import get_by_group
from indicators.compute.serializers import (
    Bb50QuerySerializer,
    BosChochQuerySerializer,
    DivergenceQuerySerializer,
    FairValueGapsQuerySerializer,
    FractalQuerySerializer,
    LiquiditySweepQuerySerializer,
    OrderBlocksQuerySerializer,
    StochasticQuerySerializer,
    SwingsQuerySerializer,
)
from marketdata.services import ensure_coverage, get_history


class BaseIndicatorComputeView(APIView):
    """Cómputo on-demand de un indicador/SMC sobre un rango de fechas
    arbitrario -- a diferencia de `indicators/viewsets/smc.py`
    (`SMCElementReadOnlyViewSet`), que solo lee lo que un `WorkflowRun` ya
    persistió. Reemplaza a `fastapi_server` (mismo `pandas_luarix` por
    debajo, mismo contrato de respuesta `{"elements": [...]}` -- ver
    `indicators/compute/elements.py`, portado de
    `fastapi_server/services/visual_elements.py`).

    `broker_account` (no `provider`) porque acá sí hay usuario autenticado
    real -- mismo patrón que `CandleViewSet`/`BacktestRun`."""

    permission_classes = [IsAuthenticated]
    query_serializer_class = None
    indicator_id: str | None = None

    def get(self, request):
        query = self.query_serializer_class(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = dict(query.validated_data)

        broker_account = get_object_or_404(BrokerAccount, pk=params.pop("broker_account"), owner=request.user)
        symbol = params.pop("symbol")
        interval = params.pop("interval")
        start = params.pop("start_date")
        end = params.pop("end_date")

        provider = None if broker_account.broker_id == "PAPER" else broker_account.broker_id.lower()
        ensure_coverage(broker_account, symbol, interval, start, end)
        df = get_history(symbol, interval, start, end, provider=provider)
        # Los accessors de pandas_luarix leen el tiempo real del INDICE del
        # DataFrame (mismo set_index que fastapi_server/services/
        # market_data_service.py::fetch_ohlcv) -- get_history() trae "date"
        # como columna, no como índice, hay que indexarlo acá.
        df = df.set_index("date")

        elements = self.compute(df, params)
        return Response(viz.elements_response(elements, indicator_id=self.indicator_id))

    def compute(self, df, params: dict) -> list[dict]:
        raise NotImplementedError


class SwingsComputeView(BaseIndicatorComputeView):
    query_serializer_class = SwingsQuerySerializer
    indicator_id = "swings"

    def compute(self, df, params):
        return viz.convert_swings(df.smc.swings(**params))


class BosChochComputeView(BaseIndicatorComputeView):
    query_serializer_class = BosChochQuerySerializer
    indicator_id = "bos_choch"

    def compute(self, df, params):
        return viz.convert_bos_choch(df.smc.bos_choch(**params))


class OrderBlocksComputeView(BaseIndicatorComputeView):
    query_serializer_class = OrderBlocksQuerySerializer
    indicator_id = "order_blocks"

    def compute(self, df, params):
        return viz.convert_order_blocks(df.smc.order_blocks(**params))


class LiquiditySweepComputeView(BaseIndicatorComputeView):
    query_serializer_class = LiquiditySweepQuerySerializer
    indicator_id = "liquidity_sweep"

    def compute(self, df, params):
        return viz.convert_liquidity_sweep(df.smc.liquidity_sweep(**params))


class FairValueGapsComputeView(BaseIndicatorComputeView):
    query_serializer_class = FairValueGapsQuerySerializer
    indicator_id = "fair_value_gaps"

    def compute(self, df, params):
        return viz.convert_fair_value_gaps(df.smc.fair_value_gaps(**params))


class FractalComputeView(BaseIndicatorComputeView):
    query_serializer_class = FractalQuerySerializer
    indicator_id = "fractal"

    def compute(self, df, params):
        return viz.convert_fractal(df.smc.fractal(**params))


class Bb50ComputeView(BaseIndicatorComputeView):
    query_serializer_class = Bb50QuerySerializer
    indicator_id = None  # multiline_series no lleva id, igual que en FastAPI

    def compute(self, df, params):
        return viz.convert_bb50(df.indicators.bb50(**params))


class StochasticComputeView(BaseIndicatorComputeView):
    query_serializer_class = StochasticQuerySerializer
    indicator_id = None

    def compute(self, df, params):
        return viz.convert_stochastic_oscillator(df.indicators.stochastic_oscillator(**params))


class DivergenceComputeView(BaseIndicatorComputeView):
    query_serializer_class = DivergenceQuerySerializer
    indicator_id = "divergence"

    def compute(self, df, params):
        stochastic = df.indicators.stochastic_oscillator(
            length=params["stochastic_length"], d_length=params["stochastic_d_length"]
        )
        result = df.analysis.divergence(indicator=stochastic[params["source"]], length=params["length"])
        return viz.convert_divergence(result)


class IndicatorCatalogView(APIView):
    """Catálogo estático (indicators/compute/catalog.py) -- reemplaza los 3
    endpoints de fastapi_server (GET /indicators, /smc, /analysis, cada uno
    filtrado por group). Acá un solo path con el group como parámetro."""

    permission_classes = [IsAuthenticated]

    def get(self, request, group):
        return Response(get_by_group(group))
