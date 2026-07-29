import json

from django.conf import settings
from django.db import migrations

# "Use Candles"/"Use Indicator": round auxiliary sub-nodes (node_kind=subnode,
# never executed by the engine, same as Broker/PaperBroker) that mark which
# node's real output feeds the builder's candle chart -- replaces the
# previous approach of the chart auto-showing every indicator node via a
# client-side recompute (see the plan: "100% opt-in", nothing shows on the
# chart unless explicitly wired to one of these). Both are pure catalog
# additions -- the frontend already has full graph topology (nodes+edges) to
# know which parent node has one of these attached, no new backend execution
# logic needed. Same "fixture is the source of truth" pattern as
# 0015/0024/0046.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CATEGORIES_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"

# Existing node types that gain a new OPTIONAL "chart" input slot (unlike On
# Candle's required "broker" slot) -- any node whose real output already
# carries chart-worthy data (candles, or a classic indicator's own computed
# value).
NODES_WITH_NEW_CHART_SLOT = ["on-candle", "get-candles", "ema", "rsi", "stochastic", "bollinger-bands"]
NEW_SUBNODE_TYPES = ["use-candles", "use-indicator"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_chart_subnodes(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    categories_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(CATEGORIES_FIXTURE_PATH)}
    chart_category = categories_by_pk["chart"]
    NodeCategory.objects.get_or_create(
        pk="chart",
        defaults={
            "label": chart_category["label"],
            "icon": chart_category["icon"],
            "color_var": chart_category["color_var"],
        },
    )

    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}

    for pk in NODES_WITH_NEW_CHART_SLOT:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is not None:
            node.inputs = definitions_by_pk[pk]["inputs"]
            node.save(update_fields=["inputs"])

    for pk in NEW_SUBNODE_TYPES:
        # Defensivo: en una BD fresca (test/CI/clone nuevo), esta migración
        # lee el fixture TAL COMO ESTÁ HOY, no como estaba cuando se escribió
        # -- si un catálogo posterior le quitó estos tipos (pasó con
        # "use-candles"/"use-indicator"), no hay nada que sembrar. Sin este
        # chequeo, un `KeyError` acá tumbaba cualquier `migrate` desde cero.
        fields = definitions_by_pk.get(pk)
        if fields is None:
            continue
        NodeDefinition.objects.get_or_create(
            pk=pk,
            defaults={
                "label": fields["label"],
                "category_id": fields["category"],
                "tier": fields["tier"],
                "icon": fields["icon"],
                "description": fields["description"],
                "summary_key": fields["summary_key"],
                "inputs": fields["inputs"],
                "outputs": fields["outputs"],
                "params": fields["params"],
                "dynamic_inputs": fields["dynamic_inputs"],
                "is_executable": fields["is_executable"],
                "label_template": fields["label_template"],
                "node_kind": fields["node_kind"],
            },
        )


def remove_chart_subnodes(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=NEW_SUBNODE_TYPES).delete()
    for pk in NODES_WITH_NEW_CHART_SLOT:
        node = NodeDefinition.objects.filter(pk=pk).first()
        if node is not None:
            node.inputs = [i for i in node.inputs if i.get("id") != "chart"]
            node.save(update_fields=["inputs"])
    # La categoría "chart" no se borra al revertir -- mismo criterio que
    # 0015_broker_subnode.py con "connections" (podría tener otras
    # NodeDefinition futuras dependiendo de ella).


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0046_paperbroker_subnode"),
    ]

    operations = [
        migrations.RunPython(add_chart_subnodes, remove_chart_subnodes),
    ]
