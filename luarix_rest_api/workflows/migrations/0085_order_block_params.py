from django.db import migrations

# Bullish/Bearish Order Block -- revisión nodo-a-nodo del grupo Smart Money.
# El algoritmo (`_core/order_blocks.py::build_order_blocks`) ya está
# verificado bit a bit contra el oráculo de referencia LuxAlgo
# (app/tradingview/smc_indicator.py) sobre datos reales de BTC diario --
# esta migración solo destapa los 7 parámetros reales que el accessor ya
# acepta y que hoy están hardcodeados/invisibles: `lookback`/`atr_period`
# (el executor los leía de config, pero el catálogo nunca los declaró) y
# `high_vol_multiplier`/`volatility_method`/`ob_mitigation`/
# `confluence_filter`/`include_mitigated` (ni siquiera el executor los
# pasaba). Todos los defaults preservan el comportamiento actual. También
# corrige el mismo bug "time" vs "date" ya encontrado en el resto del grupo.
TARGET_TYPES = ["bullish-ob", "bearish-ob"]

NEW_PARAMS_EXTRA = [
    {"key": "lookback", "label": "Lookback", "type": "number", "default": 50,
     "hint": "Velas para confirmar el pivote de estructura que origina el Order Block."},
    {"key": "atr_period", "label": "ATR Period", "type": "number", "default": 200},
    {"key": "high_vol_multiplier", "label": "High Volatility Multiplier", "type": "number", "default": 2.0,
     "hint": "Una vela con rango >= este múltiplo del ATR se trata como anómala (mecha), y no define el borde de la zona."},
    {"key": "volatility_method", "label": "Volatility Method", "type": "select", "default": "atr",
     "options": [
         {"label": "ATR", "value": "atr"},
         {"label": "Cumulative Mean Range", "value": "cumulative_mean_range"},
     ]},
    {"key": "ob_mitigation", "label": "Mitigation", "type": "select", "default": "high_low",
     "hint": "High/Low: una mecha que perfora la zona ya la invalida. Close: exige un cierre más allá.",
     "options": [
         {"label": "High/Low", "value": "high_low"},
         {"label": "Close", "value": "close"},
     ]},
    {"key": "confluence_filter", "label": "Confluence Filter", "type": "boolean", "default": False,
     "hint": "Exige que la vela de ruptura tenga sesgo direccional real en el cuerpo, no solo una mecha."},
    {"key": "include_mitigated", "label": "Include Mitigated", "type": "boolean", "default": False},
]

NEW_OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "top", "type": "number"},
    {"key": "bottom", "type": "number"},
    {"key": "mid", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]

OLD_OUTPUT_FIELDS = [
    {"key": "time", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "top", "type": "number"},
    {"key": "bottom", "type": "number"},
    {"key": "mid", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]


def _apply(apps, add_params: bool, fields):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for type_id in TARGET_TYPES:
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        params = node.params
        existing_keys = {p.get("key") for p in params}
        if add_params:
            params = params + [p for p in NEW_PARAMS_EXTRA if p["key"] not in existing_keys]
        else:
            extra_keys = {p["key"] for p in NEW_PARAMS_EXTRA}
            params = [p for p in params if p.get("key") not in extra_keys]
        node.params = params

        outputs = node.outputs
        outputs[0]["fields"] = fields
        node.outputs = outputs
        node.save(update_fields=["params", "outputs"])


def forwards(apps, schema_editor):
    _apply(apps, True, NEW_OUTPUT_FIELDS)


def backwards(apps, schema_editor):
    _apply(apps, False, OLD_OUTPUT_FIELDS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0084_bos_choch_params"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
