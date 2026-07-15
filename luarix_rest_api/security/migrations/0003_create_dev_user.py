from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations

# Usuario dev fijo para que el frontend pueda autenticarse via JWT sin un
# flujo de login real todavia (ver docs/plans/bugs.md) — reemplazar por auth
# real cuando exista. Username/password intencionalmente simples/públicos
# (entorno de desarrollo, no producción).
DEV_USERNAME = "luarix-dev"
DEV_PASSWORD = "luarix-dev-2026"


def create_dev_user(apps, schema_editor):
    if not settings.DEBUG:
        # Nunca crear este usuario (ni su password conocido) fuera de dev.
        return
    User = apps.get_model("security", "User")
    if User.objects.filter(username=DEV_USERNAME).exists():
        return
    # set_password() no está disponible en el modelo histórico que arma el
    # framework de migraciones (solo preserva campos, no métodos de
    # AbstractBaseUser) — se hashea directo con make_password().
    User.objects.create(username=DEV_USERNAME, password=make_password(DEV_PASSWORD), is_active=True)


def remove_dev_user(apps, schema_editor):
    User = apps.get_model("security", "User")
    User.objects.filter(username=DEV_USERNAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("security", "0002_alter_user_avatar_alter_user_username"),
    ]

    operations = [
        migrations.RunPython(create_dev_user, remove_dev_user),
    ]
