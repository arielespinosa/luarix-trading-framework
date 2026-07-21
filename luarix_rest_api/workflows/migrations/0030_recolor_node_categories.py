import json

from django.conf import settings
from django.db import migrations

# Several categories shared the same `color_var` (7 collision buckets across
# 21 categories) -- 13 new dedicated CSS chart tokens (--chart-6..18, see
# app/globals.css) were added so every category gets a visually distinct
# color, except `risk`/`mock`, deliberately left unchanged. Same
# reload-from-fixture pattern as 0013/0028.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"
AFFECTED_IDS = [
    "market-data", "strategy", "execution", "processing", "ai", "apis",
    "backtesting", "optimization", "code", "debug", "visualization",
    "notifications", "connections",
]


def _load_fixture_colors():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {e["pk"]: e["fields"]["color_var"] for e in entries if e["pk"] in AFFECTED_IDS}


def apply_recolor(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    colors = _load_fixture_colors()
    for category in NodeCategory.objects.filter(pk__in=AFFECTED_IDS):
        color = colors.get(category.pk)
        if color is None:
            continue
        category.color_var = color
        category.save(update_fields=["color_var"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0029_variable_nodes_multi_variable"),
    ]

    operations = [
        migrations.RunPython(apply_recolor, noop_reverse),
    ]
