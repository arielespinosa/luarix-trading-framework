from django.db import migrations

# FVG Bullish/Bearish -- revisión nodo-a-nodo del grupo Smart Money.
# `min_gap_atr_multiple`/`atr_period`/`include_filled` ya existían en el
# accessor pero el executor nunca los pasaba -- 100% hardcodeados/
# invisibles. También corrige el mismo bug "time" vs "date" ya encontrado
# en el resto del grupo. (El fix algorítmico -- la vela intermedia debe
# tener sesgo direccional propio -- se hizo en pandas_luarix directamente,
# no es parte de esta migración de catálogo.)
TARGET_TYPES = ["fvg-bullish", "fvg-bearish"]

NEW_PARAMS_EXTRA = [
    {"key": "min_gap_atr_multiple", "label": "Min Gap (x ATR)", "type": "number", "default": 0.0,
     "hint": "Descarta gaps más chicos que este múltiplo del ATR. 0 = sin filtro de tamaño."},
    {"key": "atr_period", "label": "ATR Period", "type": "number", "default": 200},
    {"key": "include_filled", "label": "Include Filled", "type": "boolean", "default": False},
]

NEW_OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "top", "type": "number"},
    {"key": "bottom", "type": "number"},
    {"key": "direction", "type": "number"},
    {"key": "filled", "type": "boolean"},
]

OLD_OUTPUT_FIELDS = [
    {"key": "time", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "top", "type": "number"},
    {"key": "bottom", "type": "number"},
    {"key": "direction", "type": "number"},
    {"key": "filled", "type": "boolean"},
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
        ("workflows", "0085_order_block_params"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
