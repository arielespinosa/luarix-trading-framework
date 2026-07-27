import json

from django.conf import settings
from django.db import migrations

# Extiende el mismo mecanismo de opt-in "chart" que ya usan los 4 indicadores
# y los 14 tipos SMC/market-structure/divergencia (ver 0054_chart_helper_
# unification.py) a los 5 nodos de orden con executor real -- para que
# cablear un Limit Order/Stop Loss/Take Profit/etc. a "Use in Chart" pinte su
# nivel de precio en el chart del builder, igual que ya pasa con un swing o
# un order block. `stop-order`/`trailing-stop`/`stop-limit` quedan afuera a
# propósito: no tienen NodeExecutor real (is_executable=False), mismo
# criterio que el resto del catálogo "preview".
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"

NODES_WITH_NEW_CHART_SLOT = [
    "market-order", "limit-order", "stop-loss", "take-profit", "tranche-entry",
]


def _load_fixture_entries():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        return json.load(f)


def add_order_chart_slot(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries()}

    for pk in NODES_WITH_NEW_CHART_SLOT:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is not None:
            node.inputs = definitions_by_pk[pk]["inputs"]
            node.save(update_fields=["inputs"])


def remove_order_chart_slot(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    for pk in NODES_WITH_NEW_CHART_SLOT:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is not None:
            node.inputs = [i for i in node.inputs if i.get("id") != "chart"]
            node.save(update_fields=["inputs"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0056_merge_20260726_1751"),
    ]

    operations = [
        migrations.RunPython(add_order_chart_slot, remove_order_chart_slot),
    ]
