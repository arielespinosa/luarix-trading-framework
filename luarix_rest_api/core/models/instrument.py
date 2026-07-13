from django.db import models

from core.models.abstracts import TimestampedModel


class Instrument(TimestampedModel):
    """Catálogo real de símbolos/pares — reemplaza el `CharField(max_length=20)`
    repetido de forma independiente en Strategy/Fractal/BacktestRun (entre
    otros). Vive en `core` (no en `marketdata`) a propósito: `marketdata` está
    enrutado a una base de datos física distinta (`BacktestingRouter`,
    luarix_rest_api/db_router.py) — un FK real de Postgres entre apps en bases
    de datos distintas no es posible, y `strategies`/`backtesting` necesitan
    una FK real acá. `base_asset`/`quote_asset` quedan en blanco al sembrarse
    (no hay forma confiable de derivarlos de "BTCUSDT" sin una lista de quote
    assets conocidos) — se completan a mano vía admin si hace falta.
    Deliberadamente NO se usa para `Candle.symbol`/`Candle.provider` (ver
    marketdata/models/candle.py) — esa tabla está particionada por symbol,
    forzar una FK ahí complica el particionado nativo de Postgres (y ahora,
    además, cruzaría bases de datos) sin beneficio real."""

    symbol = models.CharField(max_length=20, primary_key=True)  # "BTCUSDT"
    base_asset = models.CharField(max_length=10, blank=True)
    quote_asset = models.CharField(max_length=10, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.symbol
