from django.db import migrations

# Fase A del retrofit de mapeo de widget por tipo de parametro (ver plan
# "perdona-esto-lo-vas-agile-music.md"). Dos correcciones de tipo, sin tocar
# labels/hints/defaults -- solo el campo "type" de claves puntuales, para no
# tener que retipear texto con tildes a mano (riesgo de mojibake ya conocido
# en este proyecto):
#
# 1. `"type": "boolean"` -> `"type": "switch"`. El frontend (`ParamType` en
#    lib/builder-nodes.ts) SOLO reconoce "switch" -- "boolean" nunca matcheaba
#    ningun branch de `ParamField` y caia al Input de texto generico,
#    corrompiendo el valor booleano real al string literal "true"/"false" en
#    cuanto el usuario lo tocaba. 11 parametros en 9 nodos.
# 2. `get-candles.start_date`/`end_date`: `"type": "text"` -> `"type":
#    "datetime"` (tipo nuevo en el frontend, Popover+Calendar+hora) -- son
#    fechas, no texto libre.
TARGET_TYPES = [
    "merge", "bos", "choch", "equal-high", "equal-low",
    "bullish-ob", "bearish-ob", "fvg-bullish", "fvg-bearish",
]

BOOLEAN_KEYS = {"include_stale", "confluence_filter", "include_mitigated", "include_filled"}

DATETIME_NODE = "get-candles"
DATETIME_KEYS = {"start_date", "end_date"}


def _retype(apps, old_type, new_type, keys, node_types):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for node in NodeDefinition.objects.filter(pk__in=node_types):
        changed = False
        for param in node.params:
            if param.get("key") in keys and param.get("type") == old_type:
                param["type"] = new_type
                changed = True
        if changed:
            node.save(update_fields=["params"])


def forwards(apps, schema_editor):
    _retype(apps, "boolean", "switch", BOOLEAN_KEYS, TARGET_TYPES)
    _retype(apps, "text", "datetime", DATETIME_KEYS, [DATETIME_NODE])


def backwards(apps, schema_editor):
    _retype(apps, "switch", "boolean", BOOLEAN_KEYS, TARGET_TYPES)
    _retype(apps, "datetime", "text", DATETIME_KEYS, [DATETIME_NODE])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0089_numeric_threshold_params"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
