from django.db import migrations

# Fase B, grupo Context, del retrofit de mapeo de widget por tipo de
# parametro. `context`/`get-variable` no tienen params escalares (solo
# `variable-list`, ya expression-capaz por fila via `resolve_row_value` --
# excluido a propósito). De los 2 nodos restantes:
# - `set-variable.write_context` (switch): gana el toggle -- un flag que en
#   teoría podría venir de otro nodo (ej. un detector de "modo backtest").
# - `item-at-index.index` (number): gana el toggle -- el índice a extraer
#   podría venir de otro nodo (ej. un contador en `context_data`).
TARGETS = [
    ("set-variable", "write_context"),
    ("item-at-index", "index"),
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
        ("workflows", "0094_database_ops_expression_toggle"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
