from django.db import migrations

# `get-candles` gana un param `symbol` (blank = hereda `tick.symbol` de la
# corrida, mismo patrón que ya usan `timeframe`/`broker`) -- antes de esto
# el nodo no tenia forma de leer velas de un simbolo distinto al de la
# corrida, y ademas dependia de `tick` sin ningun fallback para armar la
# consulta (crash real en "Execute" standalone sin trigger -- ver la
# revision nodo-a-nodo del grupo Database Operations).
NEW_PARAMS = [
    {
        "key": "symbol",
        "label": "Symbol",
        "type": "text",
        "default": "",
        "hint": "Blank = same symbol as the strategy/trigger.",
    },
    {
        "key": "timeframe",
        "label": "Timeframe",
        "type": "select",
        "default": "",
        "hint": "Blank = same timeframe as the trigger.",
        "options": [
            {"label": "1m", "value": "1m"},
            {"label": "5m", "value": "5m"},
            {"label": "15m", "value": "15m"},
            {"label": "1h", "value": "1h"},
            {"label": "4h", "value": "4h"},
            {"label": "1d", "value": "1d"},
            {"label": "1w", "value": "1w"},
            {"label": "1M", "value": "1M"},
            {"label": "3M", "value": "3M"},
            {"label": "6M", "value": "6M"},
            {"label": "12M", "value": "12M"},
        ],
    },
    {"key": "limit", "label": "Limit", "type": "number", "default": 500, "hint": "Max candles to fetch."},
    {
        "key": "broker",
        "label": "Broker",
        "type": "select",
        "default": "",
        "hint": "Blank = same broker/provider as the run.",
        "dynamic_options": "brokerCatalog",
    },
    {"key": "start_date", "label": "Start Date", "type": "text", "default": "", "hint": "Optional. Blank = no lower bound."},
    {
        "key": "end_date",
        "label": "End Date",
        "type": "text",
        "default": "",
        "hint": "Optional. Blank = up to the current tick (never the future, even if set).",
    },
]

OLD_PARAMS = [p for p in NEW_PARAMS if p["key"] != "symbol"]


def apply_new_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="get-candles").update(params=NEW_PARAMS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="get-candles").update(params=OLD_PARAMS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0067_orders_use_strategy_symbol"),
    ]

    operations = [
        migrations.RunPython(apply_new_params, reverse),
    ]
