import json

from django.conf import settings
from django.db import migrations

# El título del nodo (label_template, ej. "{label} {period}") y el subtítulo
# (`summaryFor()` en el frontend) mostraban el mismo valor de config dos
# veces -- 77 tipos de nodo (indicadores con período, nodos HTTP/websocket
# con URL, nodos de variable con nombre, etc.) tenían este patrón. El
# fixture ya se actualizó a `"{label}"` para esos 77 -- esta migración solo
# re-vuelca `label_template` a las filas ya existentes, mismo patrón que
# 0010_load_label_templates.py.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"


def _load_fixture_label_templates():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {entry["pk"]: entry["fields"].get("label_template", "") for entry in entries}


def apply_stripped_templates(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    fixture_templates = _load_fixture_label_templates()
    for definition in NodeDefinition.objects.all():
        template = fixture_templates.get(definition.type)
        if template is None:
            continue
        definition.label_template = template
        definition.save(update_fields=["label_template"])


def noop_reverse(apps, schema_editor):
    # Los templates viejos con sufijo de parámetro no se restauran al
    # revertir -- eran una decisión de UI ya revertida por pedido explícito,
    # no un dato que valga la pena preservar en la migración inversa.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0012_workflowrun_closed_trades_workflowrun_open_positions_and_more"),
    ]

    operations = [
        migrations.RunPython(apply_stripped_templates, noop_reverse),
    ]
