from django.db import migrations

# `swing-high`/`swing-low`/`hh`/`ll` declaraban un campo de output "time",
# pero verifique que el output REAL nunca lo incluye -- las velas que
# fluyen por `resolve_df` traen "date" como columna (no "time"), y estos 4
# nodos devuelven `_records(df)` tal cual, sin agregar ningun campo propio.
# Renombrado del campo declarado para que coincida con la realidad -- no
# cambia ningun comportamiento de ejecucion, solo la documentacion/preview
# del catalogo. Confirmado en la revision nodo-a-nodo del grupo Market
# Structure.
TARGET_TYPES = ["swing-high", "swing-low", "hh", "ll"]

NEW_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]

OLD_FIELDS = [
    {"key": "time", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]


def _apply(apps, fields):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id in TARGET_TYPES:
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        outputs = node.outputs
        outputs[0]["fields"] = fields
        node.outputs = outputs
        node.save(update_fields=["outputs"])


def apply_new_fields(apps, schema_editor):
    _apply(apps, NEW_FIELDS)


def reverse(apps, schema_editor):
    _apply(apps, OLD_FIELDS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0077_structure_trend_length_param"),
    ]

    operations = [
        migrations.RunPython(apply_new_fields, reverse),
    ]
