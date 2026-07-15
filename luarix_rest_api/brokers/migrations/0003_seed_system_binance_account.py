import os

from django.conf import settings
from django.db import migrations

# Cuenta "del sistema" para que el cache de velas (marketdata.CandleViewSet)
# tenga con qué credenciales pedirle a Binance lo que falte — solo por
# comodidad/testing del usuario dev fijo (security/migrations/0003). Un
# usuario real debe crear su propia BrokerAccount con sus propias keys (ver
# docs/plans/bugs.md). testnet=False a propósito: get_historical_candles no
# necesita auth real para datos públicos de mercado, y hace falta MAINNET
# (los datos ya cargados en Candle vienen de ahí) — las credenciales TEST_*
# se usan solo porque son las únicas presentes en .env hoy.
DEV_USERNAME = "luarix-dev"
ACCOUNT_NAME = "system-binance"


def seed_system_binance_account(apps, schema_editor):
    if not settings.DEBUG:
        # Nunca sembrar credenciales reales de Binance fuera de dev.
        return
    User = apps.get_model("security", "User")
    BrokerAccount = apps.get_model("brokers", "BrokerAccount")

    user = User.objects.filter(username=DEV_USERNAME).first()
    if user is None:
        return  # security.0003 no corrió (entorno sin el usuario dev) — no-op

    if BrokerAccount.objects.filter(owner=user, name=ACCOUNT_NAME).exists():
        return

    BrokerAccount.objects.create(
        owner=user,
        broker="BINANCE",
        name=ACCOUNT_NAME,
        api_key=os.environ.get("TEST_BINANCE_API_KEY", ""),
        api_secret=os.environ.get("TEST_BINANCE_API_SECRET", ""),
        testnet=False,
    )


def remove_system_binance_account(apps, schema_editor):
    BrokerAccount = apps.get_model("brokers", "BrokerAccount")
    BrokerAccount.objects.filter(name=ACCOUNT_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("brokers", "0002_initial"),
        ("security", "0003_create_dev_user"),
    ]

    operations = [
        migrations.RunPython(seed_system_binance_account, remove_system_binance_account),
    ]
