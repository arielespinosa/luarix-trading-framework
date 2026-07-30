from django.db import migrations

# Activa `expansion`/`consolidation` -- nuevo par de conceptos de regimen de
# volatilidad, disenados y aprobados explicitamente en la revision
# nodo-a-nodo del grupo Market Structure. Reusan el ATR de Wilder ya
# implementado en pandas_luarix (`compute_atr`), sin indicador nuevo
# inventado desde cero:
#   expansion: una vela cuyo rango >= multiplier * ATR(atr_period).
#   consolidation: una ventana de `window` velas cuyo rango TOTAL
#                  <= multiplier * ATR(atr_period).
CANDLE_OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
]

EXPANSION_PARAMS = [
    {"key": "atr_period", "label": "ATR Period", "type": "number", "default": 200},
    {"key": "multiplier", "label": "Multiplier", "type": "number", "default": 2.0},
]

CONSOLIDATION_PARAMS = [
    {"key": "window", "label": "Window", "type": "number", "default": 10},
    {"key": "atr_period", "label": "ATR Period", "type": "number", "default": 200},
    {"key": "multiplier", "label": "Multiplier", "type": "number", "default": 1.0},
]


def activate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id, params in [("expansion", EXPANSION_PARAMS), ("consolidation", CONSOLIDATION_PARAMS)]:
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        node.params = params
        outputs = node.outputs
        outputs[0]["fields"] = CANDLE_OUTPUT_FIELDS
        node.outputs = outputs
        node.is_executable = True
        node.save(update_fields=["params", "outputs", "is_executable"])


def deactivate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id in ["expansion", "consolidation"]:
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        node.params = []
        outputs = node.outputs
        outputs[0].pop("fields", None)
        node.outputs = outputs
        node.is_executable = False
        node.save(update_fields=["params", "outputs", "is_executable"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0079_activate_hl_lh"),
    ]

    operations = [
        migrations.RunPython(activate, deactivate),
    ]
