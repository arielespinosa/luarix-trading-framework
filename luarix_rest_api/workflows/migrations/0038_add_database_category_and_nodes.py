import json

from django.conf import settings
from django.db import migrations

# New "Database Operations" category plus its first two node types --
# save-candle/get-candles, real DB read/write nodes (not another
# broker-feed primitive). Same get_or_create pattern as 0032_add_demand_zone.py
# for the NodeDefinition rows; the NodeCategory row uses the same approach.
CATEGORY_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"
NODE_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
NEW_CATEGORY = "database"
NEW_TYPES = ["save-candle", "get-candles"]


def add_database_category_and_nodes(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    with open(CATEGORY_FIXTURE_PATH, encoding="utf-8") as f:
        category_entries = json.load(f)
    category_fields = next(e["fields"] for e in category_entries if e["pk"] == NEW_CATEGORY)
    NodeCategory.objects.get_or_create(pk=NEW_CATEGORY, defaults=category_fields)

    with open(NODE_FIXTURE_PATH, encoding="utf-8") as f:
        node_entries = json.load(f)
    by_pk = {e["pk"]: e["fields"] for e in node_entries if e["pk"] in NEW_TYPES}

    for pk in NEW_TYPES:
        fields = by_pk[pk]
        NodeDefinition.objects.get_or_create(
            pk=pk,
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
                "node_kind": fields.get("node_kind", "standard"),
            },
        )


def remove_database_category_and_nodes(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition.objects.filter(pk__in=NEW_TYPES).delete()
    NodeCategory.objects.filter(pk=NEW_CATEGORY).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0037_fractal_start_index_date"),
    ]

    operations = [
        migrations.RunPython(add_database_category_and_nodes, remove_database_category_and_nodes),
    ]
