import json

from django.conf import settings
from django.db import migrations

# Get Variable's `read_context` switch + `field_key` param are removed --
# replaced by a frontend picker where each `variables` row's own `value`
# decides context-vs-input per row (blank = context, a `{{ $node[...] }}`
# token = that specific connected node's field), resolved unconditionally by
# the redesigned `GetVariableExecutor`. Also drops the now-unused
# `variable_list_mode` key from both Set/Get Variable's `variables` param
# (the frontend's `NodeParam.variableListMode` concept is retired along with
# it -- Set Variable's own row editor never needed more than one mode).
# Same reload-from-fixture pattern as 0037/0039.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["get-variable", "set-variable"]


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
        ("workflows", "0039_fractal_output_fields"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
