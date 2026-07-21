"""semester-range/yearly-range are superseded by hh/ll (market-structure).
The one live reference (strategy 37/graph 36) was already retyped to hh/ll
by 0033, so these two NodeDefinition rows are now unreferenced and safe to
delete despite WorkflowNode.type's on_delete=PROTECT (workflows/models/
node.py). Deliberately depends on 0033 so migrate can never run this out of
order and delete a still-referenced row -- if any OTHER WorkflowNode
anywhere still references these (a graph this session's research didn't
find), .delete() raises ProtectedError and the migration aborts loudly
instead of silently orphaning that graph."""

from django.db import migrations

_REMOVED_TYPES = ["semester-range", "yearly-range"]


def remove_definitions(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=_REMOVED_TYPES).delete()


def noop_reverse(apps, schema_editor):
    # Recreating these rows on reverse isn't implemented -- reversing this
    # migration alone (without also reversing 0033 first) would leave
    # graph 36's nodes pointing at hh/ll with no path back to the deleted
    # rows anyway. Same "don't resurrect superseded catalog data" convention
    # as 0013/0028's noop_reverse.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0033_rewire_strategy37_yearly_semester_to_hh_ll"),
    ]

    operations = [
        migrations.RunPython(remove_definitions, noop_reverse),
    ]
