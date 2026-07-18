import json

from django.conf import settings
from django.db import migrations

# Mismo patrón que 0007_fase7_ipda_nodes_executable.py: el fixture es la
# única fuente de verdad para el contenido del catálogo -- esta migración
# solo re-lee `inputs`/`outputs` (ahora con `data_type` agregado por nodo,
# ver docs/plans/) y los vuelca a las filas ya existentes de NodeDefinition.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"


def _load_fixture_ports():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {entry["pk"]: (entry["fields"]["inputs"], entry["fields"]["outputs"]) for entry in entries}


def add_port_data_types(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    fixture_ports = _load_fixture_ports()
    for definition in NodeDefinition.objects.all():
        inputs, outputs = fixture_ports.get(definition.type, (None, None))
        if inputs is None:
            continue
        definition.inputs = inputs
        definition.outputs = outputs
        definition.save(update_fields=["inputs", "outputs"])


def strip_port_data_types(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for definition in NodeDefinition.objects.all():
        changed = False
        for port in definition.inputs:
            if port.pop("data_type", None) is not None:
                changed = True
        for port in definition.outputs:
            if port.pop("data_type", None) is not None:
                changed = True
        if changed:
            definition.save(update_fields=["inputs", "outputs"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0007_fase7_ipda_nodes_executable"),
    ]

    operations = [
        migrations.RunPython(add_port_data_types, strip_port_data_types),
    ]
