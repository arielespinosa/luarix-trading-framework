from django.db import migrations

# Activa `hl` (Higher Low) y `lh` (Lower High) -- mismo patron exacto que
# `hh`/`ll` (ya ejecutables), mismo helper `_filter_by_swing_classification`,
# cero codigo algoritmico nuevo en pandas_luarix. Confirmado en la revision
# nodo-a-nodo del grupo Market Structure: HL/LH quedaban afuera por decision
# de alcance, no por falta de un algoritmo que los respalde.
NEW_PARAMS = [
    {"key": "lookback", "label": "Lookback", "type": "number", "default": 5},
]

OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]

TARGET_TYPES = ["hl", "lh"]


def activate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id in TARGET_TYPES:
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        node.params = NEW_PARAMS
        outputs = node.outputs
        outputs[0]["fields"] = OUTPUT_FIELDS
        node.outputs = outputs
        node.is_executable = True
        node.save(update_fields=["params", "outputs", "is_executable"])


def deactivate(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id in TARGET_TYPES:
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
        ("workflows", "0078_swing_fields_time_to_date"),
    ]

    operations = [
        migrations.RunPython(activate, deactivate),
    ]
