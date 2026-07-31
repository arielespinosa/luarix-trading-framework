from django.db import migrations

# Fase B, grupo Smart Money (subgrupo 5d), del retrofit de mapeo de widget
# por tipo de parametro. Todos los `number` ganan `expression_toggle` --
# `levels`/`method` (select, opciones fijas) quedan afuera. Este nodo no
# tiene params cosméticos (color/lineWidth/lineStyle).
TARGETS = [
    ("liquidity-sweep", "max_age_bars"),
    ("liquidity-sweep", "lookback"),
    ("liquidity-sweep", "equal_threshold"),
    ("liquidity-sweep", "atr_period"),
    ("liquidity-sweep", "tolerance_pct"),
    ("liquidity-sweep", "max_confirmation_bars"),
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
        ("workflows", "0099_equal_levels_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
