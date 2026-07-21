import json

from django.conf import settings
from django.db import migrations

# hh/ll/structure-trend gained real executors (workflows/execution/nodes/
# market_structure.py) -- reload their is_executable/params/outputs from the
# fixture. hl/lh deliberately stay untouched (literal scope decision, not
# full HH/HL/LH/LL symmetry). Same reload-from-fixture pattern as 0028/0031.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["hh", "ll", "structure-trend"]


def _load_fixture_rows():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {e["pk"]: e["fields"] for e in entries if e["pk"] in AFFECTED_TYPES}


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    rows = _load_fixture_rows()
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.params = fields["params"]
        definition.outputs = fields["outputs"]
        definition.is_executable = fields["is_executable"]
        definition.save(update_fields=["params", "outputs", "is_executable"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0030_recolor_node_categories"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
