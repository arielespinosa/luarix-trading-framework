from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from brokers.models import Broker
from core.choices import TimeframeChoices

# Mismas etiquetas que fastapi_server/catalog/intervals.py -- paridad de UX.
INTERVAL_LABELS = {
    "1s": "1 segundo", "1m": "1 minuto", "3m": "3 minutos", "5m": "5 minutos",
    "15m": "15 minutos", "30m": "30 minutos", "1h": "1 hora", "2h": "2 horas",
    "4h": "4 horas", "6h": "6 horas", "8h": "8 horas", "12h": "12 horas",
    "1d": "1 día", "3d": "3 días", "1w": "1 semana", "1M": "1 mes",
    # Sintéticas (`core/choices.py::TimeframeChoices.MONTH3/6/12`) -- ningún
    # broker las soporta de verdad, se listan igual porque son un servicio
    # del sistema (resample de "1M"), no una capacidad propia de cada
    # provider -- ver `marketdata/synthetic_timeframes.py`.
    "3M": "3 meses", "6M": "6 meses", "12M": "12 meses",
}


class ProviderCatalogView(APIView):
    """Reemplaza `GET /providers` de fastapi_server -- mismo shape
    (`{id, name, description, assets, intervals}`), pero `assets` sale del
    catálogo real de `Broker.instruments` (M2M, Fase 7) en vez de un JSON
    estático embebido. Solo se listan brokers con al menos un instrumento
    vinculado -- hoy solo Binance."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        intervals = list(TimeframeChoices.values)
        providers = []
        for broker in Broker.objects.filter(is_active=True).prefetch_related("instruments"):
            assets = list(broker.instruments.values_list("symbol", flat=True))
            if not assets:
                continue
            providers.append({
                "id": broker.code.lower(),
                "name": broker.label,
                "description": f"Datos de mercado de {broker.label}.",
                "assets": assets,
                "intervals": intervals,
            })
        return Response(providers)


class IntervalCatalogView(APIView):
    """Reemplaza `GET /intervals` de fastapi_server."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response([
            {"id": value, "label": INTERVAL_LABELS.get(value, value)} for value in TimeframeChoices.values
        ])
