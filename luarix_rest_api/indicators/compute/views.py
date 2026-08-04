import pandas_luarix  # noqa: F401  (registra los accessors df.smc/df.indicators/df.analysis)
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from brokers.models import BrokerAccount
from indicators.compute import elements as viz
from indicators.compute.catalog import get_by_group
from indicators.compute.serializers import (
    AtrQuerySerializer,
    Bb50QuerySerializer,
    BosChochQuerySerializer,
    ConsolidationQuerySerializer,
    DemandZoneQuerySerializer,
    DivergenceQuerySerializer,
    EmaQuerySerializer,
    EqualLevelQuerySerializer,
    ExpansionQuerySerializer,
    FairValueGapsQuerySerializer,
    FractalQuerySerializer,
    LiquiditySweepQuerySerializer,
    OrderBlocksQuerySerializer,
    RsiQuerySerializer,
    StochasticQuerySerializer,
    SwingClassificationQuerySerializer,
    SwingsQuerySerializer,
)
from marketdata.services import ensure_coverage, get_history
from workflows.execution.nodes.market_structure import _filter_by_swing_classification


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

        try:
            elements = self.compute(df, params)
        except ValueError:
            # Menos filas que las que el indicador necesita para su warm-up
            # (p. ej. `atr_period=200` sobre un rango corto) -- mismo
            # criterio que ya usan los NodeExecutor equivalentes
            # (`ExpansionExecutor`/`ConsolidationExecutor`/etc.,
            # `workflows/execution/nodes/market_structure.py`): no hay
            # suficiente historia todavía, no es un error del cliente.
            elements = []
        return Response(viz.elements_response(elements, indicator_id=self.indicator_id))

    def compute(self, df, params: dict) -> list[dict]:
        raise NotImplementedError


class SwingsComputeView(BaseIndicatorComputeView):
    """Llama a las MISMAS 2 funciones atómicas que usan `SwingHighExecutor`/
    `SwingLowExecutor` (`workflows/execution/nodes/smc.py`) -- antes llamaba
    a la función COMBINADA `df.smc.swings()`, que podía dar un resultado
    distinto al de una estrategia real (ver el plan)."""

    query_serializer_class = SwingsQuerySerializer
    indicator_id = "swings"

    def compute(self, df, params):
        high = df.smc.swing_high(length=params["length"])
        low = df.smc.swing_low(length=params["length"])
        return viz.convert_swings(high, low)


class BosChochComputeView(BaseIndicatorComputeView):
    query_serializer_class = BosChochQuerySerializer
    indicator_id = "bos_choch"

    def compute(self, df, params):
        return viz.convert_bos_choch(df.smc.bos_choch(**params))


class OrderBlocksComputeView(BaseIndicatorComputeView):
    """Llama a las MISMAS 2 funciones atómicas que usan
    `BullishOrderBlockExecutor`/`BearishOrderBlockExecutor`
    (`workflows/execution/nodes/smc.py`) -- antes llamaba a la función
    COMBINADA `df.smc.order_blocks()`, mismo problema que `SwingsComputeView`
    arriba (ver el plan)."""

    query_serializer_class = OrderBlocksQuerySerializer
    indicator_id = "order_blocks"

    def compute(self, df, params):
        bullish = df.smc.bullish_order_block(**params)
        bearish = df.smc.bearish_order_block(**params)
        return viz.convert_order_blocks(bullish, bearish)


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


class EmaComputeView(BaseIndicatorComputeView):
    """Misma función que `EmaExecutor` (`workflows/execution/nodes/classic.py`)
    -- `df.indicators.ema()`. El param `length`/`source` acá tiene los MISMOS
    defaults que el nodo del workflow (que internamente los llama `period`/
    `source`, pero pasa `length=period` al accessor)."""

    query_serializer_class = EmaQuerySerializer
    indicator_id = None

    def compute(self, df, params):
        return viz.convert_ema(df.indicators.ema(**params))


class RsiComputeView(BaseIndicatorComputeView):
    """Misma función que `RsiExecutor` -- `df.indicators.rsi()`."""

    query_serializer_class = RsiQuerySerializer
    indicator_id = None

    def compute(self, df, params):
        return viz.convert_rsi(df.indicators.rsi(**params))


class AtrComputeView(BaseIndicatorComputeView):
    """Misma función que `AtrExecutor` -- `df.indicators.atr()`."""

    query_serializer_class = AtrQuerySerializer
    indicator_id = None

    def compute(self, df, params):
        return viz.convert_atr(df.indicators.atr(**params))


class EqualHighComputeView(BaseIndicatorComputeView):
    """Misma función que `EqualHighExecutor` -- `df.smc.equal_high()`, SIN
    ningún param (el executor tampoco pasa ninguno, solo usa los defaults
    del accessor) y SIN el filtro de cercanía al precio (`max_distance_pct`
    del nodo) -- ese es un filtro de puntuación de la estrategia, no de la
    función de cálculo, mismo criterio que ya usa el chart del builder para
    dibujar EqualLevel (ver el plan)."""

    query_serializer_class = EqualLevelQuerySerializer
    indicator_id = "equal_high"

    def compute(self, df, params):
        records = df.smc.equal_high(as_records=True)
        return viz.convert_equal_levels(records, "equal-high")


class EqualLowComputeView(BaseIndicatorComputeView):
    """Misma función que `EqualLowExecutor` -- `df.smc.equal_low()`, mismo
    criterio que `EqualHighComputeView` arriba."""

    query_serializer_class = EqualLevelQuerySerializer
    indicator_id = "equal_low"

    def compute(self, df, params):
        records = df.smc.equal_low(as_records=True)
        return viz.convert_equal_levels(records, "equal-low")


class HhComputeView(BaseIndicatorComputeView):
    """Misma función que `HhExecutor` -- `df.smc.swing_high()` +
    `_filter_by_swing_classification` (importada del propio executor, no
    reimplementada -- ver `workflows/execution/nodes/market_structure.py`)."""

    query_serializer_class = SwingClassificationQuerySerializer
    indicator_id = "hh"

    def compute(self, df, params):
        swing_high = df.smc.swing_high(length=params["length"])
        classified = _filter_by_swing_classification(swing_high, "high", higher=True)
        return viz.convert_swing_classification(classified, "hh", "high")


class LlComputeView(BaseIndicatorComputeView):
    """Misma función que `LlExecutor`."""

    query_serializer_class = SwingClassificationQuerySerializer
    indicator_id = "ll"

    def compute(self, df, params):
        swing_low = df.smc.swing_low(length=params["length"])
        classified = _filter_by_swing_classification(swing_low, "low", higher=False)
        return viz.convert_swing_classification(classified, "ll", "low")


class HlComputeView(BaseIndicatorComputeView):
    """Misma función que `HlExecutor` -- swing LOW más alto que el anterior."""

    query_serializer_class = SwingClassificationQuerySerializer
    indicator_id = "hl"

    def compute(self, df, params):
        swing_low = df.smc.swing_low(length=params["length"])
        classified = _filter_by_swing_classification(swing_low, "low", higher=True)
        return viz.convert_swing_classification(classified, "hl", "low")


class LhComputeView(BaseIndicatorComputeView):
    """Misma función que `LhExecutor` -- swing HIGH más bajo que el anterior."""

    query_serializer_class = SwingClassificationQuerySerializer
    indicator_id = "lh"

    def compute(self, df, params):
        swing_high = df.smc.swing_high(length=params["length"])
        classified = _filter_by_swing_classification(swing_high, "high", higher=False)
        return viz.convert_swing_classification(classified, "lh", "high")


class ExpansionComputeView(BaseIndicatorComputeView):
    """Misma función que `ExpansionExecutor` -- `df.smc.expansion()`."""

    query_serializer_class = ExpansionQuerySerializer
    indicator_id = "expansion"

    def compute(self, df, params):
        return viz.convert_expansion(df.smc.expansion(**params))


class ConsolidationComputeView(BaseIndicatorComputeView):
    """Misma función que `ConsolidationExecutor` -- `df.smc.consolidation()`.
    A diferencia de las demás vistas, pasa el `df` completo (sin filtrar) a
    `convert_consolidation` además del resultado -- necesario para agrupar
    corridas consecutivas en zonas (ver `elements.py`)."""

    query_serializer_class = ConsolidationQuerySerializer
    indicator_id = "consolidation"

    def compute(self, df, params):
        consolidated = df.smc.consolidation(**params)
        return viz.convert_consolidation(df, consolidated)


class DemandZoneComputeView(BaseIndicatorComputeView):
    """Misma función que `DemandZoneExecutor` -- `df.smc.demand_zone()`. El
    nodo del workflow resuelve `origin`/`length`/`side`/`offset_pct` desde un
    sub-nodo "Origin" conectado en el grafo (hoy solo "Fractal") -- acá, sin
    grafo, se exponen como params directos con los mismos defaults del
    accessor."""

    query_serializer_class = DemandZoneQuerySerializer
    indicator_id = "demand_zone"

    def compute(self, df, params):
        return viz.convert_demand_zone(df.smc.demand_zone(**params))


class IndicatorCatalogView(APIView):
    """Catálogo estático (indicators/compute/catalog.py) -- reemplaza los 3
    endpoints de fastapi_server (GET /indicators, /smc, /analysis, cada uno
    filtrado por group). Acá un solo path con el group como parámetro."""

    permission_classes = [IsAuthenticated]

    def get(self, request, group):
        return Response(get_by_group(group))
