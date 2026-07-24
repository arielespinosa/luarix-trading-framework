import json

from django.conf import settings
from django.db import migrations

# New concrete Broker sub-node type: "paperbroker" -- a simulated broker, no
# real BrokerAccount/credentials needed, that lets an On Candle node "go back
# in time" and operate forward from a chosen `start_date` instead of always
# starting from "now" like the real broker sub-nodes (binance/kucoin/
# bitunix). Same "fixture is the source of truth" pattern as
# 0024_add_bitunix_subnode.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_paperbroker_subnode(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    fields = definitions_by_pk["paperbroker"]
    NodeDefinition.objects.get_or_create(
        pk="paperbroker",
        defaults={
            "label": fields["label"],
            "category_id": fields["category"],
            "group_id": fields["group"],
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
            "node_kind": fields["node_kind"],
        },
    )


def remove_paperbroker_subnode(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk="paperbroker").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0045_broker_account_param"),
    ]

    operations = [
        migrations.RunPython(add_paperbroker_subnode, remove_paperbroker_subnode),
    ]
