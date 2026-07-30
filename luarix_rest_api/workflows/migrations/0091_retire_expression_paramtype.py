from django.db import migrations

# Fase A del retrofit de mapeo de widget por tipo de parametro. El
# `ParamType` aislado `"expression"` (frontend) se retira -- un param
# expresion-capaz ahora es su TIPO REAL (number/text/etc.) mas
# `expression_toggle: true`, para que el modo Fixed muestre el widget
# tipado correcto en vez de un `<Input>` de texto generico ciego al tipo.
# Los 3 usos existentes migran sin cambiar el `default` ni ningun otro
# campo -- solo `type` (a su tipo real) y el `expression_toggle` nuevo.
TARGETS = [
    ("limit-order", "price", "number"),
    ("notify-telegram", "chatId", "text"),
    ("numeric-threshold", "threshold", "number"),
]


def _apply(apps, add_toggle):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for node_type, key, real_type in TARGETS:
        node = NodeDefinition.objects.filter(pk=node_type).first()
        if node is None:
            continue
        changed = False
        for param in node.params:
            if param.get("key") != key:
                continue
            if add_toggle and param.get("type") == "expression":
                param["type"] = real_type
                param["expression_toggle"] = True
                changed = True
            elif not add_toggle and param.get("type") == real_type and param.get("expression_toggle"):
                param["type"] = "expression"
                param.pop("expression_toggle", None)
                changed = True
        if changed:
            node.save(update_fields=["params"])


def forwards(apps, schema_editor):
    _apply(apps, add_toggle=True)


def backwards(apps, schema_editor):
    _apply(apps, add_toggle=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0090_boolean_switch_and_datetime_params"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
