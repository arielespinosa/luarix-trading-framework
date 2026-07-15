from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations

# Usuario real del equipo, dueño de la estrategia "IPDAFractals" (Fase 7,
# ver docs/plans/bugs.md) -- mismo criterio DEBUG-only que "luarix-dev"
# (security/migrations/0003_create_dev_user.py): útil para tener un pk
# determinístico en este entorno de dev/demo, no para producción real (ahí
# se da de alta a mano, sin password conocido, ver Fase 5).
LUIS_USERNAME = "luis"
LUIS_PASSWORD = "luis-dev-2026"


def create_luis_user(apps, schema_editor):
    if not settings.DEBUG:
        return
    User = apps.get_model("security", "User")
    if User.objects.filter(username=LUIS_USERNAME).exists():
        return
    User.objects.create(username=LUIS_USERNAME, password=make_password(LUIS_PASSWORD), is_active=True)


def remove_luis_user(apps, schema_editor):
    User = apps.get_model("security", "User")
    User.objects.filter(username=LUIS_USERNAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("security", "0004_deactivate_dev_user_if_not_debug"),
    ]

    operations = [
        migrations.RunPython(create_luis_user, remove_luis_user),
    ]
