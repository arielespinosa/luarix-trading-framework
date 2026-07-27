import uuid

from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from brokers.models import BrokerAccount
from marketdata.models import Candle
from marketdata.partition_utils import partition_key
from marketdata.serializers import CandleSerializer
from marketdata.services import dedupe_candles_by_time, ensure_coverage
from marketdata.synthetic_timeframes import get_or_build_history, is_synthetic_timeframe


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

        # `interval` sintético (3M/6M/12M, ver
        # `marketdata/synthetic_timeframes.py`) -- se resamplea de "1M" en
        # vez de leer `Candle` directo; `ensure_coverage` arriba ya
        # garantizó la "1M" subyacente. `notices` (mismo shape que
        # `ServerLogEntry` del frontend) solo se agrega cuando de verdad
        # hubo que construir algo -- así el cliente solo dispara el aviso
        # cuando aplica (ver `lib/run-store.ts::applyServerLog`).
        if is_synthetic_timeframe(interval):
            provider = None if broker_account.broker_id == "PAPER" else broker_account.broker_id.lower()
            df, constructed = get_or_build_history(provider, symbol, interval, start, end)
            rows = df.rename(columns={"date": "time"}).to_dict("records")
            serializer = CandleSerializer(rows, many=True)
            payload = {"data": serializer.data, "count": len(serializer.data)}
            if constructed:
                message = (
                    f"{len(constructed)} vela(s) de {interval} para {symbol} se construyeron a "
                    "partir de datos mensuales (1M) -- no son datos cacheados originales."
                )
                payload["notices"] = [{
                    "id": uuid.uuid5(uuid.NAMESPACE_OID, f"info:{message}").hex,
                    "time": timezone.now().isoformat(),
                    "level": "info",
                    "message": message,
                }]
            return Response(payload)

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
            queryset = dedupe_candles_by_time(Candle.objects.filter(
                symbol=symbol, interval_code=interval, time__range=(start, end)
            ))
        else:
            key = partition_key(broker_account.broker_id.lower(), symbol)
            queryset = Candle.objects.filter(
                provider_symbol=key, interval_code=interval, time__range=(start, end)
            ).order_by("time")
        serializer = CandleSerializer(queryset, many=True)
        return Response({"data": serializer.data, "count": len(serializer.data)})
