import json

from django.conf import settings
from django.db import migrations

# `get-candles`' Timeframe param gana "1M" (real, faltaba) y las 3
# sintéticas "3M"/"6M"/"12M" (resampleadas de "1M" al vuelo, ver
# `marketdata/synthetic_timeframes.py`) -- solo tiene sentido acá (una
# LECTURA de velas históricas); On Candle/Market Stream (triggers en vivo)
# deliberadamente no las ofrecen, ver el plan. Mismo "fixture es la fuente
# de verdad, la migración la aplica a la fila en BD" que 0045/0047.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
NODE_PK = "get-candles"

_PREVIOUS_OPTIONS = [
    {"label": "1m", "value": "1m"},
    {"label": "5m", "value": "5m"},
    {"label": "15m", "value": "15m"},
    {"label": "1h", "value": "1h"},
    {"label": "4h", "value": "4h"},
    {"label": "1d", "value": "1d"},
    {"label": "1w", "value": "1w"},
]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_synthetic_timeframe_options(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk=NODE_PK).first()
    if node is None:
        return
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    node.params = definitions_by_pk[NODE_PK]["params"]
    node.save(update_fields=["params"])


def remove_synthetic_timeframe_options(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk=NODE_PK).first()
    if node is None:
        return
    for param in node.params:
        if param.get("key") == "timeframe":
            param["options"] = _PREVIOUS_OPTIONS
    node.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0047_chart_subnodes"),
    ]

    operations = [
        migrations.RunPython(add_synthetic_timeframe_options, remove_synthetic_timeframe_options),
    ]
