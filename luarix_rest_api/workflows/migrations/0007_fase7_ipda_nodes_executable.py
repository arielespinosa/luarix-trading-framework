import json

from django.conf import settings
from django.db import migrations

# 6 ya existían en el catálogo sin executor (fractal/atr/bullish-divergence/
# bearish-divergence/semester-range/yearly-range); tranche-entry y
# numeric-threshold son entradas NUEVAS -- se leen del fixture (única fuente
# de verdad, evita duplicar los campos acá) en vez de recrearlas a mano.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"

NEW_EXECUTABLE_TYPES = [
    "fractal", "atr", "bullish-divergence", "bearish-divergence",
    "semester-range", "yearly-range", "tranche-entry", "numeric-threshold",
]


def mark_and_create_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    with open(FIXTURE_PATH, encoding="utf-8") as f:
        fixture_by_pk = {entry["pk"]: entry["fields"] for entry in json.load(f)}

    for type_key in NEW_EXECUTABLE_TYPES:
        fields = dict(fixture_by_pk[type_key])
        fields["is_executable"] = True
        category_id = fields.pop("category")
        NodeDefinition.objects.update_or_create(type=type_key, defaults={**fields, "category_id": category_id})


def unmark_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type__in=NEW_EXECUTABLE_TYPES).update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0006_fase5_generic_nodes_executable"),
    ]

    operations = [
        migrations.RunPython(mark_and_create_executable, unmark_executable),
    ]
