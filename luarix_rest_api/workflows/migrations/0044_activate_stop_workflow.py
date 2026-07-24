from django.db import migrations

# stop-workflow ya existe en el catálogo como fila decorativa
# (is_executable=False) — ahora que tiene NodeExecutor real
# (workflows/execution/nodes/flow_control.py::StopWorkflowExecutor)
# se marca como ejecutable para que el frontend deje de mostrar
# "Preview only" y el engine deje de skippearlo por "no executor".
ACTIVATED_TYPES = ["stop-workflow"]


def activate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=ACTIVATED_TYPES).update(is_executable=True)


def deactivate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=ACTIVATED_TYPES).update(is_executable=False)


class Migration(migrations.Migration):
    dependencies = [
        ("workflows", "0043_nodedocumentation"),
    ]
    operations = [
        migrations.RunPython(activate, deactivate),
    ]
