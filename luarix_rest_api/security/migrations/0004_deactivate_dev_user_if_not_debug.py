from django.conf import settings
from django.db import migrations

DEV_USERNAME = "luarix-dev"


def deactivate_dev_user(apps, schema_editor):
    if settings.DEBUG:
        return
    # No se borra (CASCADE arrastraria Strategy/BacktestRun/BrokerAccount
    # reales que ya existan en esta BD de dev bajo este usuario) -- solo se
    # desactiva para que no pueda autenticarse mas alla de DEBUG=True.
    User = apps.get_model("security", "User")
    User.objects.filter(username=DEV_USERNAME).update(is_active=False)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("security", "0003_create_dev_user"),
    ]

    operations = [
        migrations.RunPython(deactivate_dev_user, noop_reverse),
    ]
