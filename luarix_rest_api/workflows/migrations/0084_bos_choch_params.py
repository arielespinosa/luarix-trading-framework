from django.db import migrations

# BOS/CHOCH -- revisión nodo-a-nodo del grupo Smart Money. `lookback`
# (pivot-confirmation length, hardcodeado a 50) y `confluence_filter`
# (filtro de sesgo direccional en la vela de ruptura, ya implementado en
# pandas_luarix pero nunca expuesto) pasan a ser params reales -- ambos con
# el mismo default que ya usaba el executor, así que esto no cambia el
# comportamiento de ningún grafo existente. También corrige el mismo bug
# "time" vs "date" ya encontrado en swing-high/low/hh/ll/equal-high/low --
# el output real siempre trae "date".
TARGET_TYPES = ["bos", "choch"]

NEW_PARAMS_EXTRA = [
    {"key": "lookback", "label": "Lookback", "type": "number", "default": 50,
     "hint": "Velas para confirmar el pivote que BOS/CHOCH vigila."},
    {"key": "confluence_filter", "label": "Confluence Filter", "type": "boolean", "default": False,
     "hint": "Exige que la vela de ruptura tenga sesgo direccional real en el cuerpo, no solo una mecha "
             "que atraviesa el nivel."},
]

NEW_OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "structure_type", "type": "string"},
    {"key": "direction", "type": "number"},
]

OLD_OUTPUT_FIELDS = [
    {"key": "time", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "structure_type", "type": "string"},
    {"key": "direction", "type": "number"},
]


def _apply(apps, add_params: bool, fields):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id in TARGET_TYPES:
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        params = node.params
        existing_keys = {p.get("key") for p in params}
        if add_params:
            params = params + [p for p in NEW_PARAMS_EXTRA if p["key"] not in existing_keys]
        else:
            extra_keys = {p["key"] for p in NEW_PARAMS_EXTRA}
            params = [p for p in params if p.get("key") not in extra_keys]
        node.params = params

        outputs = node.outputs
        outputs[0]["fields"] = fields
        node.outputs = outputs
        node.save(update_fields=["params", "outputs"])


def forwards(apps, schema_editor):
    _apply(apps, True, NEW_OUTPUT_FIELDS)


def backwards(apps, schema_editor):
    _apply(apps, False, OLD_OUTPUT_FIELDS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0083_equal_level_algorithm_subnodes"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
