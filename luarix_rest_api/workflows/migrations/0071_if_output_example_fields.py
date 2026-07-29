from django.db import migrations

# `if` gana `fields` en AMBOS puertos de salida (`true`/`false`) -- son
# puertos de RUTEO, no de forma: cualquiera que dispare devuelve exactamente
# el mismo shape (`result`/`logic`/`conditions`/`upstream`), ver
# `IfExecutor.execute()`. El puerto "in" queda sin `fields` a propósito
# (mismo criterio ya usado en `get-candles`): este nodo no consume una forma
# fija -- lee lo que sea que declaren sus condiciones (`${key}` o el token
# `{{ $node["id"].json.key }}`), scoped a CUALQUIER nodo conectado, no solo
# el puerto "in" -- documentado en prosa en vez de un `fields` inventado.
NEW_OUTPUTS = [
    {
        "id": "true",
        "label": "True",
        "fields": [
            {"key": "result", "type": "boolean", "description": "Siempre `true` en este puerto."},
            {"key": "logic", "type": "string", "description": "\"and\" u \"or\" -- el modo configurado."},
            {"key": "conditions", "type": "list", "description": "Un string por condición evaluada: \"<left> <operator> <right> -> <result>\"."},
            {"key": "upstream", "type": "object", "description": "El dict del primer nodo conectado a la entrada (para resolver `${key}`), o `{}` si no hay ninguno o no es un dict."},
        ],
    },
    {
        "id": "false",
        "label": "False",
        "fields": [
            {"key": "result", "type": "boolean", "description": "Siempre `false` en este puerto."},
            {"key": "logic", "type": "string", "description": "\"and\" u \"or\" -- el modo configurado."},
            {"key": "conditions", "type": "list", "description": "Un string por condición evaluada: \"<left> <operator> <right> -> <result>\"."},
            {"key": "upstream", "type": "object", "description": "El dict del primer nodo conectado a la entrada (para resolver `${key}`), o `{}` si no hay ninguno o no es un dict."},
        ],
    },
]

OLD_OUTPUTS = [{"id": "true", "label": "True"}, {"id": "false", "label": "False"}]


def apply_new_outputs(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="if").update(outputs=NEW_OUTPUTS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="if").update(outputs=OLD_OUTPUTS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0070_flow_control_label_casing"),
    ]

    operations = [
        migrations.RunPython(apply_new_outputs, reverse),
    ]
