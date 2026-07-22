import json

from django.conf import settings
from django.db import migrations

# on-start gained a real executor (workflows/execution/nodes/events.py::
# OnStartExecutor) + new dispatch/lifecycle wiring (dispatch.py::
# dispatch_on_start, called from lifecycle.py::_deploy_or_resume on a fresh
# deploy) -- reload its is_executable flag from the fixture. Same
# reload-from-fixture pattern as 0031/0028.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["on-start"]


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
        definition.is_executable = fields["is_executable"]
        definition.save(update_fields=["is_executable"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0034_remove_semester_yearly_range"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
