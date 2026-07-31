from django.db import migrations

# Fase B, grupo Smart Money (subgrupo 5e, ultimo del grupo), del retrofit de
# mapeo de widget por tipo de parametro. `color`/`lineWidth` (cosméticos) y
# `lineStyle`/`volatility_method`/`ob_mitigation` (select, opciones fijas)
# quedan afuera, mismo criterio que el resto del grupo Smart Money.
TARGETS = [
    ("bullish-ob", "lookback"), ("bullish-ob", "atr_period"), ("bullish-ob", "high_vol_multiplier"),
    ("bullish-ob", "confluence_filter"), ("bullish-ob", "include_mitigated"),
    ("bearish-ob", "lookback"), ("bearish-ob", "atr_period"), ("bearish-ob", "high_vol_multiplier"),
    ("bearish-ob", "confluence_filter"), ("bearish-ob", "include_mitigated"),
    ("fvg-bullish", "min_gap_atr_multiple"), ("fvg-bullish", "atr_period"), ("fvg-bullish", "include_filled"),
    ("fvg-bearish", "min_gap_atr_multiple"), ("fvg-bearish", "atr_period"), ("fvg-bearish", "include_filled"),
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
        ("workflows", "0100_liquidity_sweep_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
