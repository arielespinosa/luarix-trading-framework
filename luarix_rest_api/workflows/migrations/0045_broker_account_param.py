import json

from django.conf import settings
from django.db import migrations

# The concrete Broker sub-node types (binance/kucoin/bitunix) had `params: []`
# -- zero config, identity IS the provider -- so the backend always resolved
# "the user's first active account for that provider" with no way to choose
# a specific one when a user has more than one account for the same broker.
# This adds an `account` param (a real BrokerAccount.id, dynamic_options
# resolved client-side by provider) to each -- same "fixture is the source
# of truth, migration applies it to the DB rows" pattern as 0015/0018.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CONCRETE_BROKER_TYPES = ["binance", "kucoin", "bitunix"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_account_param(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}

    for pk in CONCRETE_BROKER_TYPES:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is None:
            continue
        fields = definitions_by_pk[pk]
        node.params = fields["params"]
        node.summary_key = fields["summary_key"]
        node.save(update_fields=["params", "summary_key"])


def remove_account_param(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=CONCRETE_BROKER_TYPES).update(params=[], summary_key="")


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0044_activate_stop_workflow"),
    ]

    operations = [
        migrations.RunPython(add_account_param, remove_account_param),
    ]
