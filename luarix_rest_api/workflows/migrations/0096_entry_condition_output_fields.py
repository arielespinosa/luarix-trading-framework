from django.db import migrations

# Revisión nodo-a-nodo del grupo Strategy, último nodo (entry-condition):
# el output pasó de un `bool` a un dict con detalle (`{result, logic,
# inputs}`), mismo criterio que `IfExecutor` -- este dato alimenta el
# "Example Output"/panel Schema del frontend (`NodeDefinition.outputs[].
# fields`), igual que ya hace "if".
NEW_FIELDS = [
    {"key": "result", "type": "boolean", "description": "El resultado combinado (AND/OR de los inputs)."},
    {"key": "logic", "type": "string", "description": '"and" u "or" -- el modo configurado.'},
    {
        "key": "inputs", "type": "object",
        "description": "Un booleano por cada puerto de entrada conectado (a/b/c, o cualquiera agregado con \"+\").",
    },
]

OLD_OUTPUTS = [{"id": "out", "label": "Output", "data_type": "signal"}]
NEW_OUTPUTS = [{"id": "out", "label": "Output", "data_type": "signal", "fields": NEW_FIELDS}]


def _apply(apps, outputs):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk="entry-condition").first()
    if node is None:
        return
    node.outputs = outputs
    node.save(update_fields=["outputs"])


def forwards(apps, schema_editor):
    _apply(apps, NEW_OUTPUTS)


def backwards(apps, schema_editor):
    _apply(apps, OLD_OUTPUTS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0095_context_group_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
