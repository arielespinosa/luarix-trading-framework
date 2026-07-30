from django.db import migrations

# `structure-trend` gana un param `length` -- antes no tenia NINGUNO, pese a
# que su deteccion de BOS/CHOCH depende enteramente de ese valor (hardcodeado
# a 50, el default del propio accessor `.smc.bos_choch()`). Default 50 =
# comportamiento identico al de antes de este param. Confirmado en la
# revision nodo-a-nodo del grupo Market Structure: es el unico nodo hermano
# (swing-high/swing-low/hh/ll ya tienen su `lookback`) sin forma de ajustar
# la sensibilidad de su propia deteccion.
NEW_PARAMS = [
    {
        "key": "length",
        "label": "Length",
        "type": "number",
        "default": 50,
        "hint": "Pivot lookback for BOS/CHOCH detection -- same value swing-high/swing-low call 'Lookback'.",
    },
]

OLD_PARAMS = []


def apply_new_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="structure-trend").update(params=NEW_PARAMS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="structure-trend").update(params=OLD_PARAMS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0076_merge_20260729_2314"),
    ]

    operations = [
        migrations.RunPython(apply_new_params, reverse),
    ]
