"""Semilla manual de velas históricas reales en `marketdata.Candle`, para una
matriz fija de (broker, símbolo, temporalidad) — se corre a mano, ad hoc, NO
está enganchado a ningún cron/tarea recurrente.

- Símbolos: por defecto, cada subcarpeta de `backtests_data/` (el mismo
  símbolo por el que ya existen CSVs de backtesting) — ej. BTCUSDT, ETHUSDT...
- Temporalidades: 4h, 1d, 1M (mismo subconjunto que ya usa
  `marketdata/management/commands/load_backtests_data.py`).
- Brokers: BINANCE y BITUNIX.
- Rango: desde `--start` (default 2009-01-01, mismo sentinel "traer todo lo
  que exista" que `app/data_downloader.py` ya usa vía `config.settings.START`)
  hasta `--end` (default 2026-07-24T00:00:00 UTC).

Reutiliza `marketdata/services.py::bulk_upsert_candles` — el mismo upsert que
cualquier otro camino de escritura de velas de este repo ya usa — así que
correr este script más de una vez es siempre seguro: la PK real de `Candle`
es `(provider_symbol, interval_code, time)` (partición por broker+símbolo +
temporalidad + apertura de vela), así que un upsert nunca duplica una fila
para la misma vela — sólo sobrescribe su OHLCV con lo último que devuelva el
broker.

Limitación conocida: `BitunixMarketDataProvider.get_historical_candles`
(`app/brokers/market_data/bitunix.py`) IGNORA `start`/`end` por completo y
sólo devuelve sus ~201 velas más recientes por (símbolo, temporalidad) — gap
real y preexistente de esa integración (ya documentado en
`marketdata/services.py::ensure_coverage`), este script no lo resuelve. Las
filas de Bitunix que deja acá son entonces una foto reciente, no el historial
completo hasta `--start` que sí trae Binance.

Uso (desde `luarix_rest_api/`, con el venv activo):
    python utils/seed_candles.py
    python utils/seed_candles.py --symbols BTCUSDT ETHUSDT --timeframes 4h 1d
    python utils/seed_candles.py --brokers BINANCE
    python utils/seed_candles.py --end 2026-07-24T00:00:00
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import django

# `utils/` vive dentro de `luarix_rest_api/` (junto a manage.py) -- agregarlo
# a sys.path es lo único necesario para que `import luarix_rest_api.settings`
# resuelva; esa misma settings.py, al cargarse, agrega la raíz real del repo
# (`nexora-trading-framework/`) a sys.path -- de ahí que `app.*`/`config.*`
# sólo sean importables DESPUÉS de `django.setup()`, nunca antes.
DJANGO_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DJANGO_PROJECT_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "luarix_rest_api.settings")
django.setup()

from app.brokers.base import Broker  # noqa: E402
from app.brokers.credentials import BrokerCredentials  # noqa: E402
from app.brokers.factory import AvailableBrokers, BrokerFactory  # noqa: E402
from app.brokers.market_data.provider import DataFormat  # noqa: E402
from config import settings as app_settings  # noqa: E402

from marketdata.services import bulk_upsert_candles  # noqa: E402

DEFAULT_DATA_PATH = DJANGO_PROJECT_ROOT.parent / "backtests_data"
DEFAULT_TIMEFRAMES = ["4h", "1d", "1M"]
DEFAULT_BROKERS = ["BINANCE", "BITUNIX"]
DEFAULT_START = "2009-01-01"
DEFAULT_END = "2026-07-24T00:00:00"
# Pausa entre llamadas al broker -- ninguno de los dos está medido con
# precisión acá, este margen es deliberadamente conservador (Binance en
# particular puede banear temporalmente por exceso de peso/minuto).
REQUEST_DELAY_SECONDS = 0.5


def default_symbols(data_path: Path) -> list[str]:
    """Un símbolo por subcarpeta de `backtests_data/` -- misma fuente que
    `load_backtests_data.py` usa para saber qué símbolos existen."""
    if not data_path.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de símbolos: {data_path}")
    return sorted(p.name for p in data_path.iterdir() if p.is_dir())


def build_broker(broker_name: str) -> Broker:
    """`BrokerFactory` (mismo punto que `app/data_downloader.py` ya usa para
    esto) en vez de `marketdata/services.py::instantiate_broker` -- ese
    último construye a partir de una `BrokerAccount` de un usuario real; acá
    no hace falta ninguna (los datos de velas son públicos), así que se
    resuelven las credenciales directo de variables de entorno vía
    `config.settings`, igual que el downloader ya establecido."""
    credentials = BrokerCredentials(
        api_key=getattr(app_settings, f"{broker_name}_API_KEY", ""),
        api_secret=getattr(app_settings, f"{broker_name}_API_SECRET", ""),
        test_api_key=getattr(app_settings, f"TEST_{broker_name}_API_KEY", ""),
        test_api_secret=getattr(app_settings, f"TEST_{broker_name}_API_SECRET", ""),
    )
    return BrokerFactory.get_broker(
        broker_name=AvailableBrokers[broker_name],
        # MAINNET a propósito -- los datos ya cargados en Candle vienen de
        # ahí (mismo razonamiento que brokers/migrations/
        # 0003_seed_system_binance_account.py), y get_historical_candles no
        # necesita auth real para datos públicos de mercado.
        testnet=False,
        credentials=credentials,
        trading_mode="paper",
        allow_live_trading=False,
    )


def seed_one(broker: Broker, provider: str, symbol: str, timeframe: str, start: datetime, end: datetime) -> int:
    df = broker.market_data_provider.get_historical_candles(
        symbol, interval=timeframe, start=start, end=end, format=DataFormat.OHLCV
    )
    if df is None or df.empty:
        return 0
    bulk_upsert_candles(provider, symbol, timeframe, df)
    return len(df)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--data-path",
        default=str(DEFAULT_DATA_PATH),
        help="Carpeta con una subcarpeta por símbolo, para derivar --symbols si no se pasa explícito.",
    )
    parser.add_argument("--symbols", nargs="+", default=None, help="Símbolos a sembrar (default: carpetas de --data-path).")
    parser.add_argument("--timeframes", nargs="+", default=DEFAULT_TIMEFRAMES)
    parser.add_argument("--brokers", nargs="+", default=DEFAULT_BROKERS, choices=["BINANCE", "BITUNIX"])
    parser.add_argument("--start", default=DEFAULT_START, help="ISO date/datetime, UTC.")
    parser.add_argument("--end", default=DEFAULT_END, help="ISO date/datetime, UTC.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    symbols = args.symbols or default_symbols(Path(args.data_path))
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc)

    print(f"Símbolos ({len(symbols)}): {', '.join(symbols)}")
    print(f"Temporalidades: {', '.join(args.timeframes)}")
    print(f"Brokers: {', '.join(args.brokers)}")
    print(f"Rango solicitado: {start.isoformat()} -> {end.isoformat()}")
    if "BITUNIX" in args.brokers:
        print(
            "AVISO: Bitunix ignora el rango y sólo devuelve sus ~201 velas más "
            "recientes por (símbolo, temporalidad) -- ver docstring de este script."
        )
    print()

    total_rows = 0
    failures: list[str] = []

    for broker_name in args.brokers:
        provider = broker_name.lower()
        try:
            broker = build_broker(broker_name)
        except Exception as exc:
            msg = f"[{broker_name}] no se pudo instanciar el broker: {exc}"
            print(f"  {msg}")
            failures.append(msg)
            continue

        for symbol in symbols:
            for timeframe in args.timeframes:
                label = f"{broker_name}/{symbol}/{timeframe}"
                try:
                    rows = seed_one(broker, provider, symbol, timeframe, start, end)
                    print(f"  {label}: {rows} velas")
                    total_rows += rows
                except Exception as exc:
                    msg = f"{label}: {exc}"
                    print(f"  {label}: ERROR -- {exc}")
                    failures.append(msg)
                time.sleep(REQUEST_DELAY_SECONDS)

    print(f"\nListo -- {total_rows} velas insertadas/actualizadas en total.")
    if failures:
        print(f"{len(failures)} fallo(s):")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
