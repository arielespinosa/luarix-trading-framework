from datetime import datetime, timezone

from psql_partition.partitioning import (
    PostgresPartitioningConfig,
    PostgresPartitioningManager,
    PostgresTimePartitioningStrategy,
    PostgresTimePartitionSize,
)

from marketdata.models import Candle

# Referenciado desde settings.py::PSQLEXTRA_PARTITIONING_MANAGER. Corrido
# periódicamente vía `python manage.py pgpartition` (programar en Celery beat,
# ya configurado en el proyecto) para pre-crear las próximas particiones
# mensuales de Candle y borrar las que ya expiraron.
manager = PostgresPartitioningManager(
    [
        PostgresPartitioningConfig(
            model=Candle,
            strategy=PostgresTimePartitioningStrategy(
                start_datetime=datetime(2020, 1, 1, tzinfo=timezone.utc),
                size=PostgresTimePartitionSize(months=1),
                count=3,  # cuántas particiones futuras mantener pre-creadas
            ),
        ),
    ]
)
