from django.db import migrations

# Fase B, grupo Strategy, del retrofit de mapeo de widget por tipo de
# parametro. `numeric-threshold.threshold` ya tiene `expression_toggle`
# (migracion 0091) -- acá se agrega a `field`/`reference_field`/
# `tolerance_pct`. `comparator` es `select` de opciones fijas, excluido a
# propósito. `weighted-score` no tiene params afectados -- su único param es
# `port-weights` (N campos dinámicos por puerto, no un valor único),
# excluido a propósito (ver plan). `entry-condition` no tiene params en el
# catálogo (`logic`/`side` viven en el editor de condiciones especial, no en
# `NodeDefinition.params`).
TARGETS = [
    ("numeric-threshold", "field"),
    ("numeric-threshold", "reference_field"),
    ("numeric-threshold", "tolerance_pct"),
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
        ("workflows", "0092_flow_control_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
