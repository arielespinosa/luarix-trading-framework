import json

from django.db import migrations

# A blank-name row (`{"name":"","value":""}`) in Set/Get Variable's
# `variables` config is pure junk -- both executors already skip any row
# with no `name` (`workflows/execution/nodes/variables.py`), so it never
# affected execution, just the builder UI. Found via a real React key-
# collision report on strategy 37 (`get-variable` nodes `node_12`/`node_13`
# each had TWO blank rows -- `{"name":"","value":""}` twice -- colliding as
# React keys; `set-variable` node `node_6` had one trailing blank row too),
# but the fix is a general query, not hardcoded to that strategy: a blank
# name is never legitimate data anywhere, so it's safe to strip wherever
# found. Also drops `get-variable`'s now-dead `read_context`/`field_key`
# config keys (leftover from before this session's picker redesign,
# `0040_get_variable_picker` -- both already unused by the executor).


def clean_junk_variable_rows(apps, schema_editor):
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")
    for node in WorkflowNode.objects.filter(type_id__in=["get-variable", "set-variable"]):
        raw = node.config.get("variables")
        rows = []
        if raw:
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, list):
                rows = parsed

        cleaned = [r for r in rows if isinstance(r, dict) and r.get("name")]
        changed = raw is not None and len(cleaned) != len(rows)

        stale_keys = [k for k in ("read_context", "field_key") if k in node.config]

        if not changed and not stale_keys:
            continue

        if raw is not None:
            node.config["variables"] = json.dumps(cleaned)
        for k in stale_keys:
            del node.config[k]
        node.save(update_fields=["config"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0040_get_variable_picker"),
    ]

    operations = [
        migrations.RunPython(clean_junk_variable_rows, noop_reverse),
    ]
