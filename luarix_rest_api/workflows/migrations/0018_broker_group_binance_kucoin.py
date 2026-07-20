import json

from django.conf import settings
from django.db import migrations

# Segundo caso de sub-nodo estilo n8n, esta vez con un 3er nivel de
# agrupación: Connections > Broker (grupo) > Binance/Kucoin (definiciones
# concretas que se agregan al grafo). Reemplaza el flujo anterior de un
# único nodo "broker" genérico con un dropdown -- mismo patrón fixture-driven
# que 0015_broker_subnode.py.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CONCRETE_BROKER_TYPES = ["binance", "kucoin"]


def _load_fixture_entries(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def add_broker_group_and_concrete_types(apps, schema_editor):
    NodeGroup = apps.get_model("workflows", "NodeGroup")
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    connections = NodeCategory.objects.get(pk="connections")
    NodeGroup.objects.get_or_create(
        pk="broker",
        defaults={
            "label": "Broker",
            "category_id": connections.pk,
            "icon": connections.icon,
            "color_var": connections.color_var,
        },
    )

    definitions_by_pk = {e["pk"]: e["fields"] for e in _load_fixture_entries(FIXTURE_PATH)}
    for type_key in CONCRETE_BROKER_TYPES:
        fields = definitions_by_pk[type_key]
        NodeDefinition.objects.get_or_create(
            pk=type_key,
            defaults={
                "label": fields["label"],
                "category_id": fields["category"],
                "group_id": fields["group"],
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

    # La definición genérica "broker" (creada en 0015) queda intacta, sin
    # `group` -- necesaria para que grafos ya guardados que la referencien
    # sigan renderizando/funcionando. Al no tener grupo deja de aparecer en
    # el picker agrupado por su cuenta, sin necesitar una columna
    # is_active/deprecated nueva solo para este caso.


def remove_broker_group_and_concrete_types(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeGroup = apps.get_model("workflows", "NodeGroup")
    NodeDefinition.objects.filter(pk__in=CONCRETE_BROKER_TYPES).delete()
    NodeGroup.objects.filter(pk="broker").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0017_node_group"),
    ]

    operations = [
        migrations.RunPython(add_broker_group_and_concrete_types, remove_broker_group_and_concrete_types),
    ]
