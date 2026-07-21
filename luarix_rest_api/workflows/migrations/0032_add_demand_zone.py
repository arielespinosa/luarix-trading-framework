import json

from django.conf import settings
from django.db import migrations

# New node types -- Demand Zone (parent, mirrors On Candle+Broker exactly:
# a required bottom sub-node slot for pluggable "origin" types) and its
# first origin, Fractal. Both are brand-new rows (nothing to retrofit), same
# get_or_create pattern as 0015_broker_subnode.py.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
NEW_TYPES = ["demand-zone", "demand-zone-origin-fractal"]


def add_demand_zone(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    by_pk = {e["pk"]: e["fields"] for e in entries if e["pk"] in NEW_TYPES}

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


def remove_demand_zone(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=NEW_TYPES).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0031_activate_hh_ll_structure_trend"),
    ]

    operations = [
        migrations.RunPython(add_demand_zone, remove_demand_zone),
    ]
