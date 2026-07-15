from django.db import models

from core.models.abstracts import OwnedModel, TimestampedModel


class WatchlistItem(OwnedModel, TimestampedModel):
    """Símbolos que el usuario marcó para seguir en /markets/watchlist. No
    referencia `Instrument` a propósito: los símbolos del dashboard de
    mercados son tickers base ("BTC"), no pares como la PK de Instrument
    ("BTCUSDT")."""

    symbol = models.CharField(max_length=20)

    class Meta:
        unique_together = ("owner", "symbol")

    def __str__(self):
        return f"WatchlistItem({self.owner_id}, {self.symbol})"
