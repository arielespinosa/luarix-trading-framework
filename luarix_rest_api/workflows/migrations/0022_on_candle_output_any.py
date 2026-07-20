import json

from django.conf import settings
from django.db import migrations

# `on-candle`'s output was `data_type: "signal"`, same as every other
# "events"-category trigger -- but unlike those (cron/timer/on-order-filled/
# etc., pure pulses with no market data attached), on-candle carries real
# candle context via its required Broker sub-node + timeframe param, so
# indicator/SMC nodes (which expect `"candles"` input) should be able to
# connect to it directly. Changing it to `"candles"` outright would have
# broken the 55 existing `"signal"`-typed execution/risk-node inputs
# (market-order, buy, stop-loss's gate, max-trades, position-sizer, etc.)
# that already connect directly from on-candle today ("every candle,
# execute"). `"any"` is the existing universal-compatibility wildcard
# (see lib/builder-port-types.ts::portsCompatible on the frontend) -- 100%
# backward compatible with both. The other 16 "events" triggers are
# untouched. Fixture-driven, same pattern as prior data migrations.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
TYPE_KEY = "on-candle"


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def widen_on_candle_output(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    node_def = NodeDefinition.objects.filter(pk=TYPE_KEY).first()
    if node_def is not None:
        node_def.outputs = definitions_by_pk[TYPE_KEY]["outputs"]
        node_def.save(update_fields=["outputs"])


def revert_on_candle_output(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node_def = NodeDefinition.objects.filter(pk=TYPE_KEY).first()
    if node_def is not None:
        for port in node_def.outputs:
            if port.get("id") == "out":
                port["data_type"] = "signal"
        node_def.save(update_fields=["outputs"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0021_mark_required_params"),
    ]

    operations = [
        migrations.RunPython(widen_on_candle_output, revert_on_candle_output),
    ]
