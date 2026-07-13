from rest_framework import serializers

from indicators.models import Fractal


class FractalSerializer(serializers.ModelSerializer):
    class Meta:
        model = Fractal
        fields = [
            "id", "symbol", "timeframe", "source", "detection_run",
            "high", "low", "trend", "start_time", "high_index", "low_index",
            "created_at", "updated_at",
        ]
        # source queda siempre MANUAL en este CRUD (es el camino "el usuario
        # lo marca a mano"); DETECTED lo pondrá directo por ORM el día que
        # exista un algoritmo de detección real para este elemento.
        read_only_fields = ["id", "source", "created_at", "updated_at"]
