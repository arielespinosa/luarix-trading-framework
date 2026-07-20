import json

from django.conf import settings
from django.db import migrations

# Nuevo grupo de nodos "Mock" (Note, Image) -- pass-through puro para
# bocetar un workflow, pedido por el usuario. El fixture es la única fuente
# de verdad, mismo patrón que 0015_broker_subnode.py: esta migración solo
# aplica lo que el fixture ya declara (categoría "mock" + las 2 definiciones
# nuevas) a las filas de la base de datos.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CATEGORIES_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"
TYPE_KEYS = ["note", "image"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_mock_node_group(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    categories_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(CATEGORIES_FIXTURE_PATH)}
    mock_fields = categories_by_pk["mock"]
    NodeCategory.objects.get_or_create(
        pk="mock",
        defaults={
            "label": mock_fields["label"],
            "icon": mock_fields["icon"],
            "color_var": mock_fields["color_var"],
        },
    )

    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    for type_key in TYPE_KEYS:
        fields = definitions_by_pk[type_key]
        NodeDefinition.objects.get_or_create(
            pk=type_key,
            defaults={
                "label": fields["label"],
                "category_id": fields["category"],
                "tier": fields["tier"],
                "icon": fields["icon"],
                "description": fields["description"],
                "summary_key": fields["summary_key"],
                "inputs": fields["inputs"],
                "outputs": fields["outputs"],
                "params": fields["params"],
                "dynamic_inputs": fields["dynamic_inputs"],
                "is_executable": fields["is_executable"],
                "label_template": fields["label_template"],
            },
        )


def remove_mock_node_group(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=TYPE_KEYS).delete()
    # La categoría "mock" no se borra al revertir -- mismo criterio que
    # "connections" en 0015_broker_subnode.py.


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0022_on_candle_output_any"),
    ]

    operations = [
        migrations.RunPython(add_mock_node_group, remove_mock_node_group),
    ]
