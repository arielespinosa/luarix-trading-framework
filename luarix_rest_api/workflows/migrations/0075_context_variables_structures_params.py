from django.db import migrations

# `context` gana dos params tipo "variable-list" (mismo tipo que ya usan
# Set Variable/Get Variable): `variables` (lee/escribe context_data.variables)
# y `structures` (lee/escribe context_data.detectors, con reemplazo
# explicito del bucket completo). Redisenio pedido por el usuario en la
# revision nodo-a-nodo del grupo Data: antes este nodo solo exponia
# `dict(context_data)` completo sin filtrar (incluyendo namespaces internos
# como `_internal`/`__cached_outputs__` -- una fuga real), ahora lee Y
# escribe fila por fila, igual que Set+Get Variable combinados pero acotado
# a contexto.
NEW_PARAMS = [
    {
        "key": "variables",
        "label": "Variables",
        "type": "variable-list",
        "default": "",
        "hint": "Blank Value reads the existing context variable (or the connected Input's value) without overwriting it.",
    },
    {
        "key": "structures",
        "label": "Structures",
        "type": "variable-list",
        "default": "",
        "hint": "Blank Value reads the existing detector structure (or the connected Input's value) without overwriting it. A value REPLACES the whole structure.",
    },
]

OLD_PARAMS = []


def apply_new_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="context").update(params=NEW_PARAMS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="context").update(params=OLD_PARAMS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0074_activate_if_else"),
    ]

    operations = [
        migrations.RunPython(apply_new_params, reverse),
    ]
