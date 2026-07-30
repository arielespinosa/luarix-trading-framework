from django.db import migrations

# Numeric Threshold -- revisión nodo-a-nodo del grupo Strategy. Dos hallazgos
# reales, no un simple hardcodeo (a diferencia del resto del grupo, este
# nodo ya tenía sus 5 params declarados):
#
# 1. `threshold` ya pasaba por `resolve_node_template` en el executor (puede
#    referenciar el output de otro nodo, ej. `{{ $node["score"].json }}`),
#    pero el catálogo lo declaraba `type: "number"` -- un input numérico no
#    puede contener un token de expresión. Pasa a `type: "expression"`,
#    mismo patrón ya usado en `limit-order.price`. Según el usuario, este
#    campo YA fue "expression" antes y se perdió en algún cambio anterior --
#    esto lo restaura, no es una feature nueva.
# 2. `field` tenía `required: true`, pero el propio executor soporta
#    dejarlo vacío a propósito (comparar el número crudo de un upstream,
#    ej. el output de Weighted Score) -- `required` quedaba en contradicción
#    con un caso de uso real y documentado. Se saca `required`.
#
# Se agregan además hints a los 5 params -- ninguno tenía, y el usuario
# reportó no tener claro qué hacía cada uno.
TARGET_TYPE = "numeric-threshold"

NEW_PARAMS = [
    {
        "key": "field", "type": "text", "label": "Field", "default": "",
        "hint": "Vacío = compara directo el número que llega del nodo conectado (ej. el output de "
                "Weighted Score). Con un valor -- ej. \"slow_k\" -- extrae esa clave de un dict de "
                "indicador conectado (ej. Stochastic) en vez del número entero.",
    },
    {
        "key": "comparator", "type": "select", "label": "Comparator", "default": "gte",
        "hint": "gte/lte comparan contra Threshold. \"near\" compara Field contra Reference Field "
                "-- las dos claves del MISMO dict conectado -- dentro de Tolerance.",
        "options": [
            {"label": ">= threshold", "value": "gte"},
            {"label": "<= threshold", "value": "lte"},
            {"label": "near reference field", "value": "near"},
        ],
    },
    {
        "key": "threshold", "type": "expression", "label": "Threshold", "default": "0",
        "hint": "Solo para gte/lte. Un número fijo, o una expresión referenciando el output de otro "
                "nodo, ej. {{ $node[\"score\"].json }}.",
    },
    {
        "key": "reference_field", "type": "text", "label": "Reference Field", "default": "",
        "hint": "Solo para \"near\": la otra clave del MISMO dict que Field, para comparar entre sí "
                "(ej. \"close\" cerca de \"upper\" en un dict de Bollinger Bands).",
    },
    {
        "key": "tolerance_pct", "type": "number", "unit": "%", "label": "Tolerance", "default": 0.5,
        "hint": "Solo para \"near\": distancia relativa máxima entre Field y Reference Field para "
                "contar como \"cerca\".",
    },
]

OLD_PARAMS = [
    {"key": "field", "type": "text", "label": "Field", "default": "", "required": True},
    {
        "key": "comparator", "type": "select", "label": "Comparator", "default": "gte",
        "options": [
            {"label": ">= threshold", "value": "gte"},
            {"label": "<= threshold", "value": "lte"},
            {"label": "near reference field", "value": "near"},
        ],
    },
    {"key": "threshold", "type": "number", "label": "Threshold", "default": 0},
    {"key": "reference_field", "type": "text", "label": "Reference Field", "default": ""},
    {"key": "tolerance_pct", "type": "number", "unit": "%", "label": "Tolerance", "default": 0.5},
]


def _apply(apps, params):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk=TARGET_TYPE).first()
    if node is None:
        return
    node.params = params
    node.save(update_fields=["params"])


def forwards(apps, schema_editor):
    _apply(apps, NEW_PARAMS)


def backwards(apps, schema_editor):
    _apply(apps, OLD_PARAMS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0088_weighted_score_weights_param"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
