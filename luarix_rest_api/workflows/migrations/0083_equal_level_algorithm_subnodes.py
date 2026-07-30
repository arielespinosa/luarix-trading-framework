from django.db import migrations

# Rediseño de Equal High/Equal Low -- revisión nodo-a-nodo del grupo Smart
# Money. Antes: TODOS los parámetros algorítmicos (length/method/
# equal_threshold/atr_period/tolerance_pct/include_mitigated) estaban
# hardcodeados en el executor -- el catálogo nunca los declaró. Ahora: un
# slot de sub-nodo "Algorithm" (n8n-style, mismo patrón que Demand Zone ->
# "Origin", On Candle -> "Broker") REQUERIDO, con 2 tipos concretos
# seleccionables -- decisión explícita del usuario de no forzar una sola
# forma de calcular "niveles iguales":
#   - ATR Pivot: el algoritmo original (single-slot, fiel al Pine Script de
#     referencia LuxAlgo, ver pandas_luarix/test_pandas_luarix.py::
#     test_equal_high_low_matches_reference_smc_indicator) -- sin cambios de
#     comportamiento, solo ahora sus parámetros son configurables.
#   - Price Proximity: algoritmo nuevo (pandas_luarix/_core/equal_levels.py::
#     detect_equal_levels_price_proximity) -- agrupa TODOS los pivotes
#     cercanos en precio (no solo el par adyacente), con `search_window`
#     vacío = busca en todo el histórico disponible.
# `include_mitigated` pasa a ser un param real del nodo PADRE (aplica igual
# sin importar qué algoritmo se conectó), no de cada sub-nodo.
ALGORITHM_DATA_TYPE = "equal-level-algorithm"

ATR_PIVOT_TYPE = "equal-level-atr-pivot"
PRICE_PROXIMITY_TYPE = "equal-level-price-proximity"

SUBNODE_OUTPUT = [{"id": "out", "label": "Algorithm", "data_type": ALGORITHM_DATA_TYPE}]

ATR_PIVOT_PARAMS = [
    {"key": "lookback", "label": "Lookback", "type": "number", "default": 3,
     "hint": "Velas para confirmar un pivote (mismo criterio que Swing High/Low)."},
    {"key": "atr_period", "label": "ATR Period", "type": "number", "default": 200},
    {"key": "equal_threshold", "label": "Equal Threshold (x ATR)", "type": "number", "default": 0.1},
]

PRICE_PROXIMITY_PARAMS = [
    {"key": "lookback", "label": "Lookback", "type": "number", "default": 5,
     "hint": "Velas para confirmar un pivote (mismo criterio que Swing High/Low)."},
    {"key": "tolerance_pct", "label": "Tolerance", "type": "number", "unit": "%", "default": 0.3},
    {"key": "search_window", "label": "Search Window", "type": "number", "default": "",
     "hint": "Cuántas velas recientes considerar. Vacío = todo el histórico disponible -- una vela nueva "
             "siempre puede coincidir con un nivel viejo que sigue vigente."},
]

ALGORITHM_PORT = {
    "id": "algorithm", "label": "Algorithm", "required": True,
    "data_type": ALGORITHM_DATA_TYPE, "is_subnode_slot": True,
}

INCLUDE_MITIGATED_PARAM = {
    "key": "include_mitigated", "label": "Include Mitigated", "type": "boolean", "default": False,
    "hint": "Si un nivel de un grupo ya fue mitigado (el precio cerró más allá) antes que el resto, "
            "se recorta del grupo -- no descarta el grupo entero, salvo que queden menos de 2 miembros.",
}

# Mismo bug ya encontrado y corregido en swing-high/swing-low/hh/ll
# (0078_swing_fields_time_to_date.py): el catálogo declaraba "time", pero el
# output real (`_records(df)` sobre lo que trae `resolve_df`) siempre trae
# "date". Se corrige acá de una vez, junto con el resto de esta revisión.
NEW_OUTPUT_FIELDS = [
    {"key": "date", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]

OLD_OUTPUT_FIELDS = [
    {"key": "time", "type": "timestamp"},
    {"key": "open", "type": "number"},
    {"key": "high", "type": "number"},
    {"key": "low", "type": "number"},
    {"key": "close", "type": "number"},
    {"key": "volume", "type": "number"},
    {"key": "mitigated", "type": "boolean"},
]


def add_subnodes(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDocumentation = apps.get_model("workflows", "NodeDocumentation")

    NodeDefinition.objects.update_or_create(
        type=ATR_PIVOT_TYPE,
        defaults={
            "label": "ATR Pivot", "category_id": "smart-money", "tier": "basic",
            "icon": "Calculator01Icon", "node_kind": "subnode",
            "inputs": [], "outputs": SUBNODE_OUTPUT, "params": ATR_PIVOT_PARAMS,
            "is_executable": False,
        },
    )
    NodeDefinition.objects.update_or_create(
        type=PRICE_PROXIMITY_TYPE,
        defaults={
            "label": "Price Proximity", "category_id": "smart-money", "tier": "basic",
            "icon": "Analytics01Icon", "node_kind": "subnode",
            "inputs": [], "outputs": SUBNODE_OUTPUT, "params": PRICE_PROXIMITY_PARAMS,
            "is_executable": False,
        },
    )
    # Toda NodeDefinition necesita su fila NodeDocumentation (version="0",
    # sections vacías) -- ver test_node_docs.py::
    # test_every_node_definition_has_a_documentation_row. Se completa con
    # contenido real y version="1" al cerrar la revisión de estos 2 nodos.
    for type_id in (ATR_PIVOT_TYPE, PRICE_PROXIMITY_TYPE):
        NodeDocumentation.objects.get_or_create(node_type_id=type_id)

    for type_id in ("equal-high", "equal-low"):
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        inputs = node.inputs
        if not any(p.get("id") == "algorithm" for p in inputs):
            inputs.append(ALGORITHM_PORT)
        node.inputs = inputs

        params = node.params
        if not any(p.get("key") == "include_mitigated" for p in params):
            params.append(INCLUDE_MITIGATED_PARAM)
        node.params = params

        outputs = node.outputs
        outputs[0]["fields"] = NEW_OUTPUT_FIELDS
        node.outputs = outputs

        node.save(update_fields=["inputs", "params", "outputs"])


def remove_subnodes(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")

    for type_id in ("equal-high", "equal-low"):
        node = NodeDefinition.objects.filter(pk=type_id).first()
        if node is None:
            continue
        node.inputs = [p for p in node.inputs if p.get("id") != "algorithm"]
        node.params = [p for p in node.params if p.get("key") != "include_mitigated"]
        outputs = node.outputs
        outputs[0]["fields"] = OLD_OUTPUT_FIELDS
        node.outputs = outputs
        node.save(update_fields=["inputs", "params", "outputs"])

    WorkflowNode.objects.filter(type_id__in=[ATR_PIVOT_TYPE, PRICE_PROXIMITY_TYPE]).delete()
    NodeDefinition.objects.filter(pk__in=[ATR_PIVOT_TYPE, PRICE_PROXIMITY_TYPE]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0082_merge_20260730_1441"),
    ]

    operations = [
        migrations.RunPython(add_subnodes, remove_subnodes),
    ]
