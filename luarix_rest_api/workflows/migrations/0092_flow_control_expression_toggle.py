from django.db import migrations

# Fase B, grupo Flow Control, del retrofit de mapeo de widget por tipo de
# parametro (ver plan "perdona-esto-lo-vas-agile-music.md"). De los 4 nodos
# del grupo, solo 2 tienen params afectados -- `if`/`if-else.logic` es un
# `select` de opciones fijas (excluido a proposito, "valores predefinidos")
# y `flow-join` no tiene params.
TARGETS = [
    ("merge", "include_stale"),
    ("stop-workflow", "reason"),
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
        ("workflows", "0091_retire_expression_paramtype"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
