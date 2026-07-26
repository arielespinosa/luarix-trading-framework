import json

from django.conf import settings
from django.db import migrations

# Unifica "Use Candles"/"Use Indicator" en un solo sub-nodo genérico
# ("use-in-chart") y extiende el mismo mecanismo de opt-in a los detectores
# SMC que `lib/live-chart-shapes.ts::deriveLiveShapes` ya sabe dibujar (antes
# se pintaban automáticamente, sin gate, ver el plan). Un solo tipo de
# sub-nodo en vez de uno por "familia" de dato: `computeChartFeeds` (frontend)
# ya decide QUÉ se dibuja mirando el TIPO DEL NODO al que el helper está
# conectado (candles/ema/rsi/bullish-ob/...), no el tipo del helper -- que
# ya no necesita "saber" nada. Bonus real: `SubNodeAdderModal` filtra
# candidatos por igualdad de `data_type` sin ninguna otra restricción, así
# que hoy el picker del slot "chart" de una EMA ya ofrecía tanto "Use
# Candles" como "Use Indicator" (mismo data_type "chart") -- unificar a un
# solo tipo elimina esa ambigüedad de raíz, no es solo estética.
#
# `WorkflowNode.type` es `ForeignKey(NodeDefinition, on_delete=PROTECT)`
# (workflows/models/node.py) -- no se puede borrar `use-candles`/
# `use-indicator` mientras algún `WorkflowNode` real las referencie. Por eso
# esta migración re-apunta primero los nodos existentes al tipo unificado y
# solo después borra las filas viejas del catálogo (mismo orden a la inversa
# al revertir).
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"

OLD_SUBNODE_TYPES = ["use-candles", "use-indicator"]
NEW_SUBNODE_TYPE = "use-in-chart"

NODES_WITH_NEW_CHART_SLOT = [
    "swing-high", "swing-low", "bos", "choch", "equal-high", "equal-low",
    "liquidity-sweep", "bullish-ob", "bearish-ob", "demand-zone",
    "fvg-bullish", "fvg-bearish", "bullish-divergence", "bearish-divergence",
]

# Fields de las filas viejas, tal cual existían antes de esta migración --
# hardcodeadas (no leídas del fixture actual, que ya no las tiene) para que
# `remove_chart_helper_unification` pueda recrearlas exactamente al revertir.
OLD_SUBNODE_FIELDS = {
    "use-candles": {
        "label": "Use Candles",
        "category_id": "chart",
        "tier": "basic",
        "icon": "ChartCandlestickIcon",
        "description": "Marca este nodo como la fuente de velas real del chart visual del builder.",
        "summary_key": "",
        "inputs": [],
        "outputs": [{"id": "out", "label": "Chart", "data_type": "chart"}],
        "params": [],
        "dynamic_inputs": None,
        "is_executable": False,
        "label_template": "",
        "node_kind": "subnode",
    },
    "use-indicator": {
        "label": "Use Indicator",
        "category_id": "chart",
        "tier": "basic",
        "icon": "ChartLineData02Icon",
        "description": "Marca este indicador como visible en el chart del builder, con sus valores reales.",
        "summary_key": "",
        "inputs": [],
        "outputs": [{"id": "out", "label": "Chart", "data_type": "chart"}],
        "params": [],
        "dynamic_inputs": None,
        "is_executable": False,
        "label_template": "",
        "node_kind": "subnode",
    },
}

# A qué tipo viejo se re-apuntan los nodos "use-in-chart" al REVERTIR --
# inherentemente lossy (una vez unificados ya no se sabe si un nodo dado era
# originalmente "Use Candles" o "Use Indicator"). "use-indicator" es el
# default razonable: en la práctica hay muchos más indicadores conectados al
# chart que fuentes de velas (una sola por grafo). No se intenta reconstruir
# la distinción original.
REVERT_TARGET_TYPE = "use-indicator"


def _load_fixture_entries():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        return json.load(f)


def add_chart_helper_unification(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")

    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries()}

    new_fields = definitions_by_pk[NEW_SUBNODE_TYPE]
    NodeDefinition.objects.get_or_create(
        pk=NEW_SUBNODE_TYPE,
        defaults={
            "label": new_fields["label"],
            "category_id": new_fields["category"],
            "tier": new_fields["tier"],
            "icon": new_fields["icon"],
            "description": new_fields["description"],
            "summary_key": new_fields["summary_key"],
            "inputs": new_fields["inputs"],
            "outputs": new_fields["outputs"],
            "params": new_fields["params"],
            "dynamic_inputs": new_fields["dynamic_inputs"],
            "is_executable": new_fields["is_executable"],
            "label_template": new_fields["label_template"],
            "node_kind": new_fields["node_kind"],
        },
    )

    # Re-apunta cualquier grafo guardado que ya use los sub-nodos viejos --
    # sin esto, el paso de borrado de abajo fallaría (PROTECT) apenas
    # existiera un solo WorkflowNode real todavía apuntando a ellos.
    WorkflowNode.objects.filter(type_id__in=OLD_SUBNODE_TYPES).update(type_id=NEW_SUBNODE_TYPE)

    for pk in NODES_WITH_NEW_CHART_SLOT:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is not None:
            node.inputs = definitions_by_pk[pk]["inputs"]
            node.save(update_fields=["inputs"])

    NodeDefinition.objects.filter(pk__in=OLD_SUBNODE_TYPES).delete()


def remove_chart_helper_unification(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")

    for pk, fields in OLD_SUBNODE_FIELDS.items():
        NodeDefinition.objects.get_or_create(pk=pk, defaults=fields)

    # Re-apunta ANTES de borrar "use-in-chart" -- mismo motivo que en el
    # forward (PROTECT). Ver REVERT_TARGET_TYPE sobre por qué esto es lossy.
    WorkflowNode.objects.filter(type_id=NEW_SUBNODE_TYPE).update(type_id=REVERT_TARGET_TYPE)

    for pk in NODES_WITH_NEW_CHART_SLOT:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is not None:
            node.inputs = [i for i in node.inputs if i.get("id") != "chart"]
            node.save(update_fields=["inputs"])

    NodeDefinition.objects.filter(pk=NEW_SUBNODE_TYPE).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0053_equal_levels_max_distance_pct"),
    ]

    operations = [
        migrations.RunPython(add_chart_helper_unification, remove_chart_helper_unification),
    ]
