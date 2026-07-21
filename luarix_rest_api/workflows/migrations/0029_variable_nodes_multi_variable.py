import json

from django.conf import settings
from django.db import migrations

# `set-variable`/`get-variable`'s flat `name` (+ `value` for Set Variable)
# params are replaced by a single `variables` param -- a JSON-stringified
# list of {name, value, value_mode} rows (Set Variable) or {name} rows (Get
# Variable's context-mode multi-read) -- same reload-from-fixture pattern as
# 0027_setvariable_getvariable_params.py. Purely additive: existing
# WorkflowNode rows keep whatever `config` they already have (e.g.
# `{"name": "score"}`) -- the executors fall back to that shape when
# `config["variables"]` is absent, no data migration needed for node
# instances, only for the catalog's own `params` schema.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["set-variable", "get-variable"]


def _load_fixture_params():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {e["pk"]: e["fields"]["params"] for e in entries if e["pk"] in AFFECTED_TYPES}


def apply_updated_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    rows = _load_fixture_params()
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        params = rows.get(definition.type)
        if params is None:
            continue
        definition.params = params
        definition.save(update_fields=["params"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0028_detector_output_fields"),
    ]

    operations = [
        migrations.RunPython(apply_updated_params, noop_reverse),
    ]
