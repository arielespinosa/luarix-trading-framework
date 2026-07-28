import json

from django.conf import settings
from django.db import migrations

FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
TYPES = ["balance", "open-orders", "open-positions"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def apply(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}

    for pk in TYPES:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is None:
            continue
        fields = definitions_by_pk[pk]
        node.outputs = fields["outputs"]
        node.save(update_fields=["outputs"])


def rollback(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for pk in TYPES:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is None:
            continue
        for out in node.outputs:
            out.pop("fields", None)
        node.save(update_fields=["outputs"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0063_merge_20260728_1328"),
    ]

    operations = [
        migrations.RunPython(apply, rollback),
    ]