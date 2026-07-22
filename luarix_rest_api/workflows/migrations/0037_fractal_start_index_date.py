import json

from django.conf import settings
from django.db import migrations

# Fractal gains two new manual config params, `start_index`/`start_date` --
# same "user marks it by hand" convention already used for `high`/`low`
# (no detection algorithm exists for this node yet). Purely descriptive,
# no change to FractalKillSwitchExecutor's kill-switch logic (still only
# reads high/low). Same reload-from-fixture pattern as 0028/0031/0035.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["fractal"]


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
        definition.save(update_fields=["params"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0036_merge_20260722_0952"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
