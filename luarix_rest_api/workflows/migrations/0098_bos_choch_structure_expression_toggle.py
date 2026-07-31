from django.db import migrations

# Fase B, grupo Smart Money (subgrupo 5b), del retrofit de mapeo de widget
# por tipo de parametro. `color`/`lineWidth` (cosméticos) y `lineStyle`
# (select, opciones fijas) quedan afuera, mismo criterio que el subgrupo 5a.
TARGETS = [
    ("bos", "lookback"), ("bos", "confluence_filter"),
    ("choch", "lookback"), ("choch", "confluence_filter"),
    ("structure-trend", "length"),
    ("consolidation", "window"), ("consolidation", "atr_period"), ("consolidation", "multiplier"),
    ("expansion", "atr_period"), ("expansion", "multiplier"),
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
        ("workflows", "0097_swings_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
