from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from brokers.models import BrokerAccount
from marketdata.models import Candle
from marketdata.partition_utils import partition_key
from marketdata.serializers import CandleSerializer
from marketdata.services import ensure_coverage


class CandleViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Sin `retrieve` — `Candle` tiene PK compuesta, un detail-by-pk no tiene
    sentido acá. `list()` es el "si está en BD se sirve de ahí, si no se pide
    al broker, se guarda y se sirve": `ensure_coverage()` completa cualquier
    hueco antes de leer, `get_history()`-equivalente lee directo de Candle."""

    permission_classes = [IsAuthenticated]

    def list(self, request):
        symbol = request.query_params["symbol"]
        interval = request.query_params["interval"]
        start = parse_datetime(request.query_params["start"])
        end = parse_datetime(request.query_params["end"])
        broker_account = get_object_or_404(
            BrokerAccount, pk=request.query_params["broker_account"], owner=request.user
        )

        ensure_coverage(broker_account, symbol, interval, start, end)

        # provider_symbol (no symbol/provider sueltos) para que Postgres pode
        # directo a la partición del símbolo — de paso corrige que antes no
        # se filtraba por provider en absoluto (mezclaría símbolos iguales
        # bajo brokers distintos). PAPER no tiene partición propia -- nunca
        # se escriben velas bajo provider="paper" (ver `ensure_coverage`,
        # que directamente no hace nada para cuentas PAPER porque asume que
        # ya están cacheadas de una cuenta real) -- filtrar por esa partición
        # siempre da 0 filas. Mismo caso especial que ya usa
        # `PaperBacktestRunner.run()`/`get_history(provider=None)`.
        if broker_account.broker_id == "PAPER":
            queryset = Candle.objects.filter(
                symbol=symbol, interval_code=interval, time__range=(start, end)
            ).order_by("time")
        else:
            key = partition_key(broker_account.broker_id.lower(), symbol)
            queryset = Candle.objects.filter(
                provider_symbol=key, interval_code=interval, time__range=(start, end)
            ).order_by("time")
        serializer = CandleSerializer(queryset, many=True)
        return Response({"data": serializer.data, "count": len(serializer.data)})
