from django.db import migrations

# Fase B, grupo Smart Money (subgrupo 5a), del retrofit de mapeo de widget
# por tipo de parametro. `lookback` (number, el único que el executor
# realmente lee -- decide cuántas velas confirman un swing) gana
# `expression_toggle`. `lineStyle` (select, opciones fijas), `color` y
# `lineWidth` quedan afuera a propósito -- son puramente cosméticos (cómo
# se dibuja la línea en el chart), el executor nunca los lee, y no tiene
# sentido de negocio referenciarlos desde otro nodo. Mismo criterio se
# aplica al resto del grupo Smart Money (bos/choch/OB/FVG también tienen
# `color`/`lineWidth`).
TARGETS = [
    ("swing-high", "lookback"),
    ("swing-low", "lookback"),
    ("hh", "lookback"),
    ("hl", "lookback"),
    ("lh", "lookback"),
    ("ll", "lookback"),
]


def _apply(apps, enable: bool):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for node_type, key in TARGETS:
        node = NodeDefinition.objects.filter(pk=node_type).first()
        if node is None:
            continue
        changed = False
        for param in node.params:
            if param.get("key") != key:
                continue
            if enable:
                param["expression_toggle"] = True
            else:
                param.pop("expression_toggle", None)
            changed = True
        if changed:
            node.save(update_fields=["params"])


def forwards(apps, schema_editor):
    _apply(apps, enable=True)


def backwards(apps, schema_editor):
    _apply(apps, enable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0096_entry_condition_output_fields"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
