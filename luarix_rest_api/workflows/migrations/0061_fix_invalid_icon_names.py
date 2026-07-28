from django.db import migrations

# Ambos nombres eran inválidos -- no existen como export en
# `@hugeicons/core-free-icons` (confirmado contra el paquete real instalado
# en el frontend), así que el cliente caía siempre al ícono placeholder
# (`ZapIcon`) y logueaba un warning en consola. Nadie lo había notado antes
# porque, previo a la unificación de catálogo, el frontend nunca leía
# `NodeDefinition.icon` -- estos dos datos llevaban mal desde que se
# sembraron. Ver el plan de unificación de catálogo.
ICON_FIXES = {
    "manual-trigger": ("CursorClick01Icon", "CursorPointerIcon"),
    "numeric-threshold": ("Filter01Icon", "FilterIcon"),
}


def fix_icons(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for node_type, (_old, new_icon) in ICON_FIXES.items():
        NodeDefinition.objects.filter(type=node_type).update(icon=new_icon)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for node_type, (old_icon, _new) in ICON_FIXES.items():
        NodeDefinition.objects.filter(type=node_type).update(icon=old_icon)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0060_seed_node_documentation_sections"),
    ]

    operations = [
        migrations.RunPython(fix_icons, reverse),
    ]
