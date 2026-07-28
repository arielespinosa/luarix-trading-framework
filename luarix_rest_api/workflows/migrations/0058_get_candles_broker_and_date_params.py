import json

from django.conf import settings
from django.db import migrations

# `get-candles` gana 3 params nuevos: broker (blank = usa el proveedor
# resuelto del run, ver resolve_data_provider), start_date/end_date
# (opcionales, para filtrar un rango explícito en vez de "últimas N velas
# hasta ahora"). Ver el plan de wiring de velas + GetCandlesExecutor.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["get-candles"]


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        rows = {e["pk"]: e["fields"] for e in json.load(f) if e["pk"] in AFFECTED_TYPES}
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.params = fields["params"]
        definition.save(update_fields=["params"])


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="get-candles").update(params=[
        {"key": "timeframe", "label": "Timeframe", "type": "select", "default": "",
         "hint": "Blank = same timeframe as the trigger.",
         "options": [
             {"label": "1m", "value": "1m"}, {"label": "5m", "value": "5m"},
             {"label": "15m", "value": "15m"}, {"label": "1h", "value": "1h"},
             {"label": "4h", "value": "4h"}, {"label": "1d", "value": "1d"},
             {"label": "1w", "value": "1w"}, {"label": "1M", "value": "1M"},
             {"label": "3M", "value": "3M"}, {"label": "6M", "value": "6M"},
             {"label": "12M", "value": "12M"},
         ]},
        {"key": "limit", "label": "Limit", "type": "number", "default": 500, "hint": "Max candles to fetch."},
    ])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0057_order_nodes_chart_slot"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
