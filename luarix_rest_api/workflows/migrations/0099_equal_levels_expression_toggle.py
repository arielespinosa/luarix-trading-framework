from django.db import migrations

# Fase B, grupo Smart Money (subgrupo 5c), del retrofit de mapeo de widget
# por tipo de parametro. Solo los params del nodo PADRE (`equal-high`/
# `equal-low`) ganan `expression_toggle` -- los de los sub-nodos "Algorithm"
# (`equal-level-atr-pivot`/`equal-level-price-proximity`: `lookback`,
# `atr_period`, `equal_threshold`, `tolerance_pct`, `search_window`) quedan
# afuera a propósito: son sub-nodos SIN puertos de entrada propios
# (`inputs: []`, confirmado en el catálogo), así que no hay forma
# estructural de cablear un token `{{ $node[...] }}` hacia ellos -- el
# toggle sería un control muerto en la UI. `color`/`lineWidth` (cosméticos)
# y `lineStyle` (select) quedan afuera, mismo criterio que el resto del
# grupo.
TARGETS = [
    ("equal-high", "max_distance_pct"), ("equal-high", "include_mitigated"),
    ("equal-low", "max_distance_pct"), ("equal-low", "include_mitigated"),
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
        ("workflows", "0098_bos_choch_structure_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
