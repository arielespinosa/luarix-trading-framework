from django.db import migrations

# Normaliza el casing de los labels del grupo Flow Control -- 7 de las 17
# NodeDefinition de esta categoria estaban en MAYUSCULAS (FOR, FOR EACH, IF,
# IF ELSE, REPEAT, SWITCH, WHILE) mientras las otras 10 ya estaban en Title
# Case (Delay, Join, Match, Merge, Parallel, Retry, Return, Split, Stop
# Workflow, Wait Until) -- pedido explicito del usuario al iniciar la
# revision nodo-a-nodo de este grupo, confirmado Title Case como direccion.
# Solo el campo `label` (CharField, cosmetico) -- ningun `type_id`/param/
# executor cambia.
NEW_LABELS = {
    "for": "For",
    "for-each": "For Each",
    "if": "If",
    "if-else": "If Else",
    "repeat": "Repeat",
    "switch": "Switch",
    "while": "While",
}

OLD_LABELS = {
    "for": "FOR",
    "for-each": "FOR EACH",
    "if": "IF",
    "if-else": "IF ELSE",
    "repeat": "REPEAT",
    "switch": "SWITCH",
    "while": "WHILE",
}


def apply_new_labels(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id, label in NEW_LABELS.items():
        NodeDefinition.objects.filter(type=type_id).update(label=label)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id, label in OLD_LABELS.items():
        NodeDefinition.objects.filter(type=type_id).update(label=label)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0069_save_candle_input_example_fields"),
    ]

    operations = [
        migrations.RunPython(apply_new_labels, reverse),
    ]
