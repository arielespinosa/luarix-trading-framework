# Real NodeExecutors added for flow-control's Merge/Join gate (workflows/
# execution/nodes/flow_control.py) and all 6 Debug-category node types
# (workflows/execution/nodes/debug.py) -- see docs/plans/ for the design
# (AND-gate scoped to the same trigger's pass; Assert's safe expression
# evaluator in workflows/execution/expr.py). data-merge/data-join (Processing
# category) are a different concern, deliberately untouched here.

from django.db import migrations

NEW_EXECUTABLE_TYPES = [
    "merge",
    "flow-join",
    "print",
    "debug-log",
    "inspector",
    "breakpoint",
    "assert",
    "performance-timer",
]


def mark_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type__in=NEW_EXECUTABLE_TYPES).update(is_executable=True)


def unmark_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type__in=NEW_EXECUTABLE_TYPES).update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0018_broker_group_binance_kucoin"),
    ]

    operations = [
        migrations.RunPython(mark_executable, unmark_executable),
    ]
