from pathlib import Path

import pandas as pd
from django.conf import settings
from django.core.management.base import BaseCommand

from marketdata.models import Candle
from marketdata.partition_utils import ensure_partition_exists, partition_key

# Nombres de fichero == TimeframeChoices — "6M.csv"/"12M.csv" (y cualquier
# otro no listado acá) no son intervalos reales de Binance (max real es
# "1M") y se omiten a propósito, ver docs/plans/bugs.md.
ALLOWED_INTERVALS = {"4h", "1d", "1M"}

PROVIDER = "binance"

BATCH_SIZE = 5000


class Command(BaseCommand):
    help = "Carga los CSV de backtests_data/<symbol>/<interval>.csv a marketdata.Candle."

    def add_arguments(self, parser):
        parser.add_argument(
            "--data-path",
            default=str(Path(settings.BASE_DIR).parent / "backtests_data"),
            help="Carpeta raíz con una subcarpeta por símbolo (default: backtests_data en la raíz del repo).",
        )
        parser.add_argument("--symbol", default=None, help="Cargar solo este símbolo (ej. BTCUSDT).")

    def handle(self, *args, **options):
        data_path = Path(options["data_path"])
        if not data_path.is_dir():
            self.stderr.write(self.style.ERROR(f"No existe la carpeta: {data_path}"))
            return

        symbol_filter = options["symbol"]
        symbol_dirs = sorted(p for p in data_path.iterdir() if p.is_dir())
        if symbol_filter:
            symbol_dirs = [p for p in symbol_dirs if p.name == symbol_filter]

        total_rows = 0
        for symbol_dir in symbol_dirs:
            symbol = symbol_dir.name
            for csv_path in sorted(symbol_dir.glob("*.csv")):
                interval = csv_path.stem
                if interval not in ALLOWED_INTERVALS:
                    self.stdout.write(f"  saltando {symbol}/{csv_path.name} (intervalo no soportado)")
                    continue

                rows = self._load_csv(csv_path, symbol, interval)
                total_rows += rows
                self.stdout.write(f"  {symbol}/{interval}: {rows} velas")

        self.stdout.write(self.style.SUCCESS(f"Listo — {total_rows} velas insertadas/actualizadas en total."))

    def _load_csv(self, csv_path: Path, symbol: str, interval: str) -> int:
        ensure_partition_exists(PROVIDER, symbol)
        key = partition_key(PROVIDER, symbol)

        df = pd.read_csv(csv_path)
        # ISO8601 explícito: close_time mezcla filas con/sin microsegundos,
        # el formato fijo por defecto de pandas no tolera esa mezcla.
        df["date"] = pd.to_datetime(df["date"], utc=True, format="ISO8601")
        df["close_time"] = pd.to_datetime(df["close_time"], utc=True, format="ISO8601")

        candles = [
            Candle(
                provider=PROVIDER,
                symbol=symbol,
                provider_symbol=key,
                interval_code=interval,
                time=row.date,
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
                close_time=row.close_time,
            )
            for row in df.itertuples(index=False)
        ]

        Candle.objects.bulk_create(
            candles,
            batch_size=BATCH_SIZE,
            update_conflicts=True,
            unique_fields=["provider_symbol", "interval_code", "time"],
            update_fields=["provider", "symbol", "open", "high", "low", "close", "volume", "close_time"],
        )
        return len(candles)
