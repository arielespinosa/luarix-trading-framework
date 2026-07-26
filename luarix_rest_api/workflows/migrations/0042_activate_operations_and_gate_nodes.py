import json

from django.conf import settings
from django.db import migrations

# Activa Open Positions/Open Orders (ya existían como filas de catálogo
# decorativas, is_executable=False) ahora que tienen NodeExecutor real
# (workflows/execution/nodes/execution.py), y agrega los 2 nodos nuevos:
# Max Filled Operations (risk, gate true/false) e Item at Index (processing,
# primer executor real de esa categoría). Mismo patrón que
# 0038_add_database_category_and_nodes.py -- ninguna NodeCategory nueva en
# HEAD acá, pero "risk"/"processing"/"execution" no siempre existen todavía
# en este punto histórico si `migrate` corre desde cero (NodeCategory no se
# siembra completo vía migraciones, ver 0007/0016) -- se asegura cada una
# antes de referenciarla, mismo patrón que esas dos.
NODE_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CATEGORIES_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"
NEW_TYPES = ["max-filled-operations", "item-at-index"]
ACTIVATED_TYPES = ["open-positions", "open-orders"]


def _fields_by_pk(pks):
    with open(NODE_FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {e["pk"]: e["fields"] for e in entries if e["pk"] in pks}


def _ensure_categories(apps, category_ids):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    with open(CATEGORIES_FIXTURE_PATH, encoding="utf-8") as f:
        categories_by_pk = {e["pk"]: e["fields"] for e in json.load(f)}
    for category_id in category_ids:
        fields = categories_by_pk.get(category_id)
        if fields is None:
            continue
        NodeCategory.objects.get_or_create(
            pk=category_id,
            defaults={"label": fields["label"], "icon": fields["icon"], "color_var": fields["color_var"]},
        )


def _defaults(fields):
    return {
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
        "node_kind": fields.get("node_kind", "standard"),
    }


def activate_operations_and_gate_nodes(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    by_pk = _fields_by_pk(NEW_TYPES + ACTIVATED_TYPES)
    _ensure_categories(apps, {fields["category"] for fields in by_pk.values()})

    for pk in NEW_TYPES:
        NodeDefinition.objects.get_or_create(pk=pk, defaults=_defaults(by_pk[pk]))

    for pk in ACTIVATED_TYPES:
        NodeDefinition.objects.update_or_create(pk=pk, defaults=_defaults(by_pk[pk]))


def revert_operations_and_gate_nodes(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=NEW_TYPES).delete()
    NodeDefinition.objects.filter(pk__in=ACTIVATED_TYPES).update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0041_clean_blank_variable_rows"),
    ]

    operations = [
        migrations.RunPython(activate_operations_and_gate_nodes, revert_operations_and_gate_nodes),
    ]
