from django.conf import settings
from django.db import migrations

LUIS_USERNAME = "luis"


def deactivate_luis_user(apps, schema_editor):
    if settings.DEBUG:
        return
    # No se borra (CASCADE arrastraria la Strategy/WorkflowGraph real de
    # IPDAFractals) -- solo se desactiva, mismo criterio que "luarix-dev".
    User = apps.get_model("security", "User")
    User.objects.filter(username=LUIS_USERNAME).update(is_active=False)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("security", "0005_create_luis_user"),
    ]

    operations = [
        migrations.RunPython(deactivate_luis_user, noop_reverse),
    ]
