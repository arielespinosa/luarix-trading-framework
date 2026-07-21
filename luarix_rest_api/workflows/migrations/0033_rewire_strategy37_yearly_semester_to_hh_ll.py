"""IPDAFractals (strategy_id=37, graph_id=36) is the only live user of
semester-range/yearly-range anywhere in the database (confirmed via direct
query this session: WorkflowNode pk=1460 client_id="yearly_range"
type="yearly-range", pk=1461 client_id="semester_range" type="semester-range";
edges fractal_gate->yearly_range->bos_1d and fractal_gate->semester_range->
choch_1d). Before the NEXT migration deletes the semester-range/yearly-range
NodeDefinition rows (blocked by WorkflowNode.type's on_delete=PROTECT while
anything still references them), this one retypes those two live
WorkflowNode rows in place to hh/ll -- edges reference nodes by PK, not by
type, so the topology (fractal_gate -> hh -> bos_1d, fractal_gate -> ll ->
choch_1d) is preserved with ZERO WorkflowEdge changes.

Re-verify these exact pks/graph_id against the live database immediately
before running this in any environment other than the one audited this
session -- hardcoded pks are intentional (this is a one-off, known-scope
data fix, not a generic reusable migration)."""

from django.db import migrations

# (WorkflowNode pk, old type, new type)
_REWIRES = [
    (1460, "yearly-range", "hh"),
    (1461, "semester-range", "ll"),
]
_GRAPH_ID = 36
_NEW_CONFIG = {"lookback": 50}
_OLD_CONFIG = {"timeframe": "1d"}


def rewire_to_hh_ll(apps, schema_editor):
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")
    for pk, old_type, new_type in _REWIRES:
        node = WorkflowNode.objects.filter(pk=pk, type_id=old_type, graph_id=_GRAPH_ID).first()
        if node is None:
            continue  # already migrated, or the graph changed since -- don't clobber unrelated data
        node.type_id = new_type
        node.config = dict(_NEW_CONFIG)
        node.draw_config = {}
        node.label = None  # fall back to the new type's computed label ("HH"/"LL")
        node.save(update_fields=["type_id", "config", "draw_config", "label"])


def rewire_back_to_yearly_semester(apps, schema_editor):
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")
    for pk, old_type, new_type in _REWIRES:
        node = WorkflowNode.objects.filter(pk=pk, type_id=new_type, graph_id=_GRAPH_ID).first()
        if node is None:
            continue
        node.type_id = old_type
        node.config = dict(_OLD_CONFIG)
        node.label = None
        node.save(update_fields=["type_id", "config", "label"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0032_add_demand_zone"),
    ]

    operations = [
        migrations.RunPython(rewire_to_hh_ll, rewire_back_to_yearly_semester),
    ]
