from psql_partition.partitioning import PostgresPartitioningManager

# Candle particiona por (provider, symbol) — LIST, una partición por símbolo
# (ej. marketdata_candle_binance_btcusdt), creadas bajo demanda por
# marketdata/partition_utils.py::ensure_partition_exists() cuando aparece un
# símbolo nuevo. NO usa PostgresPartitioningManager/pgpartition: ese flujo es
# para mantenimiento PROGRAMADO (crear/borrar particiones por fecha en un
# cron) — no aplica acá, no hay "próxima partición" que anticipar por
# calendario. Ver docs/plans/bugs.md para el porqué (la estrategia RANGE-por-
# año usada antes tenía un rango fijo 2017-2031 que rompía con cualquier
# fecha fuera de ese muro).
manager = PostgresPartitioningManager([])
