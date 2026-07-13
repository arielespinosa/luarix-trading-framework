from rest_framework import serializers

from marketdata.models import Candle


class CandleSerializer(serializers.ModelSerializer):
    """Nombres de campo iguales a `CandleRow` del frontend (`time`, no
    `date`) — el endpoint responde con el mismo sobre `{data, count}` que ya
    usa `RowsResponse<CandleRow>`, sin traducción del lado del cliente."""

    class Meta:
        model = Candle
        fields = ["time", "open", "high", "low", "close", "volume", "close_time"]
