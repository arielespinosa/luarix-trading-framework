import json

from django.conf import settings
from django.db import migrations

# Hand-authored output shapes for the smart-money/detector node types --
# `outputs[0].fields` didn't exist before (no formal per-type output schema
# existed anywhere). Verified against the actual `pandas_luarix` detection
# functions' column assignments (not just their docstrings, which document a
# different `as_records=True` convenience shape none of these executors
# actually use). `fractal`'s output is a plain boolean gate (see
# `FractalKillSwitchExecutor`), not field-shaped, so it's deliberately
# excluded here.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = [
    "swing-high", "swing-low", "bos", "choch",
    "equal-high", "equal-low", "liquidity-sweep",
    "bullish-ob", "bearish-ob", "fvg-bullish", "fvg-bearish",
]


def _load_fixture_outputs():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {e["pk"]: e["fields"]["outputs"] for e in entries if e["pk"] in AFFECTED_TYPES}


def apply_updated_outputs(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    rows = _load_fixture_outputs()
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        outputs = rows.get(definition.type)
        if outputs is None:
            continue
        definition.outputs = outputs
        definition.save(update_fields=["outputs"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0027_setvariable_getvariable_params"),
    ]

    operations = [
        migrations.RunPython(apply_updated_outputs, noop_reverse),
    ]
