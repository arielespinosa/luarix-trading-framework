import json

from django.conf import settings
from django.db import migrations

# `Strategy.fractal` (FK a `indicators.Fractal`) se elimina -- IPDA no es un
# atributo especial de Strategy, es una instancia más. El rango high/low que
# antes vivía en esa FK ahora se configura directo en el nodo "fractal" (el
# `FractalKillSwitchExecutor` ya lee `node.config.get("high"/"low")`, ver
# workflows/execution/nodes/risk.py) -- antes su único param era "color".
# Fixture-driven, mismo patrón que 0022_on_candle_output_any.py.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
TYPE_KEY = "fractal"
OLD_PARAMS = [
    {"key": "color", "label": "Color", "type": "color", "default": "var(--chart-5)"},
]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_high_low_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    node_def = NodeDefinition.objects.filter(pk=TYPE_KEY).first()
    if node_def is not None:
        node_def.params = definitions_by_pk[TYPE_KEY]["params"]
        node_def.save(update_fields=["params"])


def remove_high_low_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node_def = NodeDefinition.objects.filter(pk=TYPE_KEY).first()
    if node_def is not None:
        node_def.params = OLD_PARAMS
        node_def.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0024_add_bitunix_subnode"),
    ]

    operations = [
        migrations.RunPython(add_high_low_params, remove_high_low_params),
    ]
