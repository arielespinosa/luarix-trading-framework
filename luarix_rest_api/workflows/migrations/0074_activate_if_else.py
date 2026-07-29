from django.db import migrations

# `if-else` gana un executor real (`IfElseExecutor`, subclase trivial de
# `IfExecutor` -- mismo type_key hoy es "Preview Only" porque nunca se
# registro). Confirmado en la revision nodo-a-nodo del grupo Flow Control:
# `if-else` y `if` tienen params/puertos IDENTICOS y el frontend ya los
# trata como el mismo caso -- no hay ninguna semantica propia que
# implementar, solo faltaba la activacion.
NODE_TYPE = "if-else"


def activate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type=NODE_TYPE).update(is_executable=True)


def deactivate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type=NODE_TYPE).update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0073_merge_include_stale_param"),
    ]

    operations = [
        migrations.RunPython(activate, deactivate),
    ]
