from django.db import models
from psql_partition.models import PostgresPartitionedModel
from psql_partition.types import PostgresPartitioningMethod

from core.choices import TimeframeChoices


class Candle(PostgresPartitionedModel):
    """Caché compartida de velas OHLCV — NO tiene owner (es un hecho objetivo
    del mercado, no dato de un usuario). Vive en la BD 'backtesting' (Supabase
    Postgres) vía luarix_rest_api.db_router.BacktestingRouter, para no tener
    que volver a descargar del broker cada vez que se pide un backtest sobre
    el mismo symbol+interval+rango de fechas.

    Particionado nativo de Postgres vía django-postgres-partition (paquete
    `psql_partition`) — NO TimescaleDB (Supabase lo deprecó a partir de
    Postgres 17) ni pg_partman. Particionado por LIST sobre `provider_symbol`
    (una partición por broker+símbolo, ej. `marketdata_candle_binance_btcusdt`)
    en vez de por rango de fechas — con particiones por fecha, cualquier vela
    fuera del rango pre-creado (ej. de un año no anticipado) rompe el INSERT
    hasta correr `pgpartition` a mano; particionando por símbolo, la partición
    de un símbolo no tiene ningún límite de fecha, y la única vez que hace
    falta crear una partición nueva es cuando aparece un símbolo nuevo —
    resuelto automáticamente por `marketdata/partition_utils.py::
    ensure_partition_exists()`, sin `pgpartition`/mantenimiento manual. Ver
    docs/plans/bugs.md.

    `provider_symbol` (ej. "binance_btcusdt") se calcula en Python
    (`partition_key()`), no con un `GeneratedField` de Django — se setea
    explícitamente en los únicos 2 lugares donde se crea un Candle
    (`services.py::_bulk_upsert_candles`, `management/commands/
    load_backtests_data.py`). Postgres exige que la columna de partición
    esté incluida en cualquier constraint único, incluida la primary key —
    por eso la PK usa `provider_symbol` en vez de `provider`+`symbol` sueltos
    (que se mantienen como columnas normales, filtrables igual).
    """

    class PartitioningMeta:
        method = PostgresPartitioningMethod.LIST
        key = ["provider_symbol"]

    pk = models.CompositePrimaryKey("provider_symbol", "interval_code", "time")
    time = models.DateTimeField()
    provider = models.CharField(max_length=32)  # ej. "binance"
    symbol = models.CharField(max_length=20)
    provider_symbol = models.CharField(max_length=64)  # columna de partición real, ver partition_utils.py
    interval_code = models.CharField(max_length=4, choices=TimeframeChoices.choices)
    open = models.FloatField()
    high = models.FloatField()
    low = models.FloatField()
    close = models.FloatField()
    volume = models.FloatField()
    close_time = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.provider}:{self.symbol}:{self.interval_code}@{self.time}"
