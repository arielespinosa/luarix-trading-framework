from django.db import migrations

# `stop-workflow` gana un param opcional `reason` -- en blanco preserva el
# mensaje generico de siempre ("Workflow halted by Stop Workflow node."),
# configurado queda como el mensaje real logueado (una vez que
# `engine.py::execute()` deja de descartar el mensaje real de `WorkflowHalt`
# y usa `str(exc)` en su lugar -- ver la revision nodo-a-nodo del grupo Flow
# Control). Antes era imposible saber, mirando el log, POR QUE se detuvo un
# grafo -- siempre el mismo texto generico sin importar la causa.
NEW_PARAMS = [
    {
        "key": "reason",
        "label": "Reason",
        "type": "text",
        "default": "",
        "hint": "Optional. Blank = generic \"Workflow halted\" message.",
    },
]

OLD_PARAMS = []


def apply_new_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="stop-workflow").update(params=NEW_PARAMS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="stop-workflow").update(params=OLD_PARAMS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0071_if_output_example_fields"),
    ]

    operations = [
        migrations.RunPython(apply_new_params, reverse),
    ]
