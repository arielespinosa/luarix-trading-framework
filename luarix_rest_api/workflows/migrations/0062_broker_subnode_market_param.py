import json

from django.conf import settings
from django.db import migrations

FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
TYPES = ["binance", "bitunix", "paperbroker"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_market_param(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}

    for pk in TYPES:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is None:
            continue
        fields = definitions_by_pk[pk]
        node.params = fields["params"]
        node.save(update_fields=["params"])


def remove_market_param(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for pk in TYPES:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is None:
            continue
        node.params = [p for p in node.params if p.get("key") != "market"]
        node.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0061_fix_invalid_icon_names"),
    ]

    operations = [
        migrations.RunPython(add_market_param, remove_market_param),
    ]