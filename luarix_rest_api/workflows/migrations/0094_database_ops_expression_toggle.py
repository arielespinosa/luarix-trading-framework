from django.db import migrations

# Fase B, grupo Database Operations, del retrofit de mapeo de widget por
# tipo de parametro. `get-candles`: `symbol`/`limit`/`start_date`/`end_date`
# ganan `expression_toggle`. `timeframe` y `broker` quedan afuera a propósito
# (select de opciones fijas / dynamic_options, "valores predefinidos").
# `save-candle` no tiene params en el catálogo (deliberado, ver su propio
# docstring -- un OHLCV editable a mano no se puede validar).
TARGETS = [
    ("get-candles", "symbol"),
    ("get-candles", "limit"),
    ("get-candles", "start_date"),
    ("get-candles", "end_date"),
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
        ("workflows", "0093_strategy_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
