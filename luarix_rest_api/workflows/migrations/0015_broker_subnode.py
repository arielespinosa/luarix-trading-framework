import json

from django.conf import settings
from django.db import migrations

# Primer caso concreto de sub-nodo estilo n8n: On Candle ahora requiere un
# sub-nodo "Broker" conectado (feeds market-data provider capability, no
# corre nada por sí solo) -- ver docs/plans/ para el diseño completo. El
# fixture es la única fuente de verdad, mismo patrón que 0008/0010/0013:
# esta migración solo aplica lo que el fixture ya declara a las filas de la
# base de datos, tanto creando lo nuevo (categoría "connections", definición
# "broker") como actualizando lo existente (inputs de "on-candle").
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CATEGORIES_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_broker_subnode(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    categories_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(CATEGORIES_FIXTURE_PATH)}
    connections_fields = categories_by_pk["connections"]
    NodeCategory.objects.get_or_create(
        pk="connections",
        defaults={
            "label": connections_fields["label"],
            "icon": connections_fields["icon"],
            "color_var": connections_fields["color_var"],
        },
    )

    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}

    # Update the already-existing "on-candle" row's inputs (adds the
    # required Broker slot).
    on_candle = NodeDefinition.objects.filter(pk="on-candle").first()
    if on_candle is not None:
        on_candle.inputs = definitions_by_pk["on-candle"]["inputs"]
        on_candle.save(update_fields=["inputs"])

    # Create the new "broker" sub-node definition.
    broker_fields = definitions_by_pk["broker"]
    NodeDefinition.objects.get_or_create(
        pk="broker",
        defaults={
            "label": broker_fields["label"],
            "category_id": broker_fields["category"],
            "tier": broker_fields["tier"],
            "icon": broker_fields["icon"],
            "description": broker_fields["description"],
            "summary_key": broker_fields["summary_key"],
            "inputs": broker_fields["inputs"],
            "outputs": broker_fields["outputs"],
            "params": broker_fields["params"],
            "dynamic_inputs": broker_fields["dynamic_inputs"],
            "is_executable": broker_fields["is_executable"],
            "label_template": broker_fields["label_template"],
            "node_kind": broker_fields["node_kind"],
        },
    )


def remove_broker_subnode(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk="broker").delete()
    on_candle = NodeDefinition.objects.filter(pk="on-candle").first()
    if on_candle is not None:
        on_candle.inputs = []
        on_candle.save(update_fields=["inputs"])
    # La categoría "connections" no se borra al revertir -- podría tener
    # otras NodeDefinition futuras dependiendo de ella para entonces.


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0014_nodedefinition_node_kind"),
    ]

    operations = [
        migrations.RunPython(add_broker_subnode, remove_broker_subnode),
    ]
