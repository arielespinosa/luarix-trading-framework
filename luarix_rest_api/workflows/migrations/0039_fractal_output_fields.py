import json

from django.conf import settings
from django.db import migrations

# Fractal's output port had no declared `fields` (just a bare `data_type:
# "structure"`) -- backfilled to mirror its own already-real params
# (high/low/start_index/start_date) plus its existing kill-switch `value`
# signal, so it shows up with a real form in the new "Add Object" picker
# (Set Variable/Get Variable). Same reload-from-fixture pattern as
# 0028/0031/0035/0037.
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
        definition.outputs = fields["outputs"]
        definition.save(update_fields=["outputs"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0038_add_database_category_and_nodes"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
