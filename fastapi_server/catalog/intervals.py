from fastapi_server.catalog.binance_data import load_binance_data
from fastapi_server.schemas.catalog import IntervalOut

_LABELS = {
    "1s": "1 segundo",
    "1m": "1 minuto",
    "3m": "3 minutos",
    "5m": "5 minutos",
    "15m": "15 minutos",
    "30m": "30 minutos",
    "1h": "1 hora",
    "2h": "2 horas",
    "4h": "4 horas",
    "6h": "6 horas",
    "8h": "8 horas",
    "12h": "12 horas",
    "1d": "1 día",
    "3d": "3 días",
    "1w": "1 semana",
    "1M": "1 mes",
}

INTERVALS: list[IntervalOut] = [
    IntervalOut(id=interval_id, label=_LABELS.get(interval_id, interval_id))
    for interval_id in load_binance_data()["intervals"]
]

INTERVAL_IDS: set[str] = {interval.id for interval in INTERVALS}
