from django.conf import settings
from django.db import models

from core.models import TimestampedModel


class TraderProfile(TimestampedModel):
    """Perfil público de un usuario como "trader" a seguir/copiar. One-to-one,
    no `OwnedModel` (esa es FK, permite muchos) -- un usuario tiene a lo
    sumo un perfil de trader. Reusa `User.avatar`, no duplica el campo.
    Todas las métricas de performance son manuales del propio trader,
    desacopladas del motor real de backtesting (misma filosofía que
    `marketplace.MarketplaceListing`)."""

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trader_profile")
    handle = models.CharField(max_length=32, unique=True)
    bio = models.TextField(blank=True)
    location = models.CharField(max_length=64, blank=True)
    # Marca de confianza editable solo desde el admin -- no es un permiso de
    # auth, es un dato de confianza curado manualmente, por eso no tiene
    # campo de escritura en el serializer.
    verified = models.BooleanField(default=False)
    risk_score = models.PositiveSmallIntegerField(default=5)
    return_30d = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    return_year = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    win_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    max_drawdown = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    aum_cents = models.BigIntegerField(default=0)
    trades_count = models.PositiveIntegerField(default=0)
    markets = models.JSONField(default=list, blank=True)
    profit_share_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    def __str__(self):
        return self.handle
