import json

from django.conf import settings
from django.db import migrations

# `set-variable`/`get-variable` gained real params (write/read-context
# switches, a `value` expression field, `get-variable`'s new "in" port, a
# `field_key` pass-through param) -- same reload-from-fixture pattern as
# 0013_strip_duplicated_label_templates.py, since `inputs`/`outputs`/`params`
# are plain JSONFields with no schema-level change needed.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["set-variable", "get-variable"]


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
        definition.inputs = fields["inputs"]
        definition.outputs = fields["outputs"]
        definition.params = fields["params"]
        definition.save(update_fields=["inputs", "outputs", "params"])


def noop_reverse(apps, schema_editor):
    # Old shape isn't worth restoring on revert, same rationale as 0013.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0026_workflownode_comment"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
