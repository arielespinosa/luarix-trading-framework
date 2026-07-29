from django.db import migrations

# `save-candle` gana `fields` en su puerto "in" -- el mecanismo de "Example
# Input" (mismo `NodePortField[]` que ya usan `outputs[].fields` para el
# "Example Output" del catalogo). No son parametros del nodo (sigue sin
# tenerlos, a proposito -- ver la revision nodo-a-nodo del grupo Database
# Operations: un OHLCV editable a mano no se puede validar, la via
# standalone real es conectar un `get-candles`), son el ejemplo de la UNICA
# forma estructurada que este nodo de verdad lee de su entrada: el output de
# un `get-candles` conectado (activa el guardado en bloque). Sin esa arista,
# el nodo ignora lo que llegue por "in" y usa la vela del tick actual.
NEW_INPUTS = [
    {
        "id": "in",
        "label": "Input",
        "data_type": "any",
        "fields": [
            {"key": "status", "type": "string", "description": "Solo si viene de un Get Candles conectado: \"success\" o \"error\"."},
            {"key": "symbol", "type": "string", "description": "Solo si viene de un Get Candles conectado."},
            {"key": "timeframe", "type": "string", "description": "Solo si viene de un Get Candles conectado."},
            {"key": "candles", "type": "list", "description": "Lote de velas a guardar en bloque. Sin este campo (nada conectado, o conectado a otra cosa), guarda la vela del tick actual de la corrida."},
        ],
    },
]

OLD_INPUTS = [{"id": "in", "label": "Input", "data_type": "any"}]


def apply_new_inputs(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="save-candle").update(inputs=NEW_INPUTS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="save-candle").update(inputs=OLD_INPUTS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0068_get_candles_symbol_param"),
    ]

    operations = [
        migrations.RunPython(apply_new_inputs, reverse),
    ]
