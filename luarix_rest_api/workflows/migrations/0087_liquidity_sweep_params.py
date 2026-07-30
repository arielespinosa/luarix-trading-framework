from django.db import migrations

# Liquidity Sweep -- revisión nodo-a-nodo del grupo Smart Money. Los 7
# parámetros reales del algoritmo (`length`, `levels`, `method`,
# `equal_threshold`, `atr_period`, `tolerance_pct`, `max_confirmation_bars`)
# nunca se pasaban desde el executor -- 100% hardcodeados a los defaults de
# Python. Solo `max_age_bars` (filtro de recencia del output) ya funcionaba.
# `levels`/`method` van como selects simples acá (no ameritan el sub-nodo
# "Algorithm" de Equal High/Low: acá son solo un interruptor de qué niveles
# vigilar dentro de un detector compuesto, no el detector principal).
# También corrige el mismo bug "time" vs "date" del resto del grupo.
TARGET_TYPE = "liquidity-sweep"

NEW_PARAMS_EXTRA = [
    {"key": "lookback", "label": "Lookback", "type": "number", "default": 50,
     "hint": "Velas para confirmar los pivotes de swing/equal-level que se vigilan."},
    {"key": "levels", "label": "Levels", "type": "select", "default": "swings",
     "options": [
         {"label": "Swings", "value": "swings"},
         {"label": "Equal High/Low", "value": "equal_high_low"},
         {"label": "Both", "value": "both"},
     ]},
    {"key": "method", "label": "Equal-Level Method", "type": "select", "default": "atr_pivot",
     "hint": "Solo aplica cuando Levels incluye Equal High/Low.",
     "options": [
         {"label": "ATR Pivot", "value": "atr_pivot"},
         {"label": "Price Proximity", "value": "pct_range"},
     ]},
    {"key": "equal_threshold", "label": "Equal Threshold (x ATR)", "type": "number", "default": 0.1},
    {"key": "atr_period", "label": "ATR Period", "type": "number", "default": 200},
    {"key": "tolerance_pct", "label": "Tolerance", "type": "number", "unit": "%", "default": 0.3},
    {"key": "max_confirmation_bars", "label": "Max Confirmation Bars", "type": "number", "default": 50,
     "hint": "Ventana, tras confirmarse el nivel, para que aparezca la mecha que lo barre."},
]

NEW_OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "swept_level", "type": "number"},
    {"key": "swept_level_type", "type": "string"},
    {"key": "direction", "type": "number"},
]

OLD_OUTPUT_FIELDS = [
    {"key": "time", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "swept_level", "type": "number"},
    {"key": "swept_level_type", "type": "string"},
    {"key": "direction", "type": "number"},
]


def _apply(apps, add_params: bool, fields):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk=TARGET_TYPE).first()
    if node is None:
        return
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
        ("workflows", "0086_fvg_params"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
