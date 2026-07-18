import json

from django.conf import settings
from django.db import migrations

# Mismo patrón que 0007/0008: el fixture es la única fuente de verdad para
# el contenido del catálogo -- esta migración solo re-lee `label_template`
# (agregado por node por el script de transformación, ver docs/plans/) y lo
# vuelca a las filas ya existentes de NodeDefinition.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"


def _load_fixture_label_templates():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {entry["pk"]: entry["fields"].get("label_template", "") for entry in entries}


def add_label_templates(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    fixture_templates = _load_fixture_label_templates()
    for definition in NodeDefinition.objects.all():
        template = fixture_templates.get(definition.type)
        if template is None:
            continue
        definition.label_template = template
        definition.save(update_fields=["label_template"])


def strip_label_templates(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.update(label_template="")


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0009_node_label_template"),
    ]

    operations = [
        migrations.RunPython(add_label_templates, strip_label_templates),
    ]
