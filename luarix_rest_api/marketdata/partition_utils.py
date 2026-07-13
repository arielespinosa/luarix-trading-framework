from django.db import connections

from marketdata.models import Candle

CANDLE_DB_ALIAS = "backtesting"


def partition_key(provider: str, symbol: str) -> str:
    """Nombre de partición para (provider, symbol) — la tabla real queda
    como `marketdata_candle_<key>` (ej. `marketdata_candle_binance_btcusdt`)."""
    return f"{provider}_{symbol}".lower()


def ensure_partition_exists(provider: str, symbol: str) -> None:
    """Crea la partición LIST de Candle para este (provider, symbol) si no
    existe todavía — se llama antes de cualquier insert/upsert, no hay
    mantenimiento programado (`pgpartition`) para este modelo, ver
    docs/plans/bugs.md."""
    key = partition_key(provider, symbol)
    conn = connections[CANDLE_DB_ALIAS]

    with conn.cursor() as cursor:
        cursor.execute("SELECT to_regclass(%s)", [f"public.marketdata_candle_{key}"])
        if cursor.fetchone()[0] is not None:
            return

    with conn.schema_editor() as schema_editor:
        schema_editor.add_list_partition(Candle, key, [key])
