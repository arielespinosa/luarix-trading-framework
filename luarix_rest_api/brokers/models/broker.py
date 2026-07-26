from django.db import models


class Broker(models.Model):
    """Catálogo real de brokers/exchanges soportados — reemplaza el
    `AvailableBrokerChoices` que existía acá (duplicado además como Enum en
    app/brokers/factory.py, la fuente que de verdad decide qué cliente HTTP
    instanciar; agregar un broker siempre implica escribir ese cliente, esto
    solo evita mantener dos catálogos de nombres desincronizados). `code`
    coincide con lo que espera `app/brokers/factory.py`."""

    code = models.CharField(max_length=16, primary_key=True)  # "BINANCE", "PAPER", etc.
    label = models.CharField(max_length=64)
    is_active = models.BooleanField(default=True)
    requires_passphrase = models.BooleanField(default=False)  # ej. KuCoin
    supports_testnet = models.BooleanField(default=False)
    # Espejo del atributo de capacidad `app.brokers.base.Broker.
    # supports_independent_orders` (no derivado en runtime -- mismo patrón
    # que el resto de este catálogo respecto a app/brokers/factory.py) --
    # true si este broker puede abrir/cerrar un Trade con Entry+TP+SL como
    # 3 órdenes independientes (ver workflows/execution/position_manager.py),
    # en vez de/además de OCO. False para brokers sin esa implementación
    # todavía (ej. Bitunix) o que ni siquiera existen de verdad (Kucoin).
    supports_independent_orders = models.BooleanField(default=False)
    # Catálogo real de símbolos que este broker soporta -- reemplaza el
    # GET /providers de fastapi_server (assets hardcoded solo para "binance").
    # M2M plano: un mismo Instrument puede listarse bajo varios brokers.
    instruments = models.ManyToManyField("core.Instrument", related_name="brokers", blank=True)

    def __str__(self):
        return self.code
