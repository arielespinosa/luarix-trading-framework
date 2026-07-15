from django.conf import settings
from django.db import migrations

ACCOUNT_NAME = "system-binance"


def deactivate_system_binance_account(apps, schema_editor):
    if settings.DEBUG:
        return
    # No se borra (misma razon que security.0004_deactivate_dev_user...) --
    # solo is_active=False. Las credenciales ya quedaron cifradas (ver
    # 0005/0006); si esta BD de dev se promueve de verdad, rotar/revocar esta
    # API key de Binance real es un paso de deploy aparte (ver bugs.md).
    BrokerAccount = apps.get_model("brokers", "BrokerAccount")
    BrokerAccount.objects.filter(name=ACCOUNT_NAME).update(is_active=False)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("brokers", "0006_fase5_reencrypt_existing_broker_credentials"),
    ]

    operations = [
        migrations.RunPython(deactivate_system_binance_account, noop_reverse),
    ]
