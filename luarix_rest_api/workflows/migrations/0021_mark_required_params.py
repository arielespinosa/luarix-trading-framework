import json

from django.conf import settings
from django.db import migrations

# `required: true` added to a curated set of params on already-executable
# node types (see workflows/execution/validation.py::_required_param_warnings)
# -- NOT an exhaustive pass over the catalog, matches the plan's explicit
# "infra first" scope. Fixture-driven, same pattern as prior data migrations.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
TYPES = ["numeric-threshold", "tranche-entry", "set-variable", "get-variable"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def mark_required_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    for type_key in TYPES:
        node_def = NodeDefinition.objects.filter(pk=type_key).first()
        if node_def is not None:
            node_def.params = definitions_by_pk[type_key]["params"]
            node_def.save(update_fields=["params"])


def unmark_required_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_key in TYPES:
        node_def = NodeDefinition.objects.filter(pk=type_key).first()
        if node_def is not None:
            for param in node_def.params:
                param.pop("required", None)
            node_def.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0020_node_disabled_and_error_policy"),
    ]

    operations = [
        migrations.RunPython(mark_required_params, unmark_required_params),
    ]
