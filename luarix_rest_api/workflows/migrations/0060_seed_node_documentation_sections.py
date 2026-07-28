from django.db import migrations

# Backfill `NodeDocumentation.sections` con las 7 claves fijas en blanco para
# TODO el catálogo, y crear las 2 filas que todavía no existían
# (paperbroker/use-in-chart) -- ver el plan de documentación por tabs. El
# `description_md` viejo (muy delgado, unas pocas líneas por nodo) se
# descarta a propósito, decisión explícita del usuario: la redacción real
# se hace de cero, nodo por nodo, durante la auditoría del catálogo.
SECTION_KEYS = ("description", "inputs", "parameters", "outputs", "examples", "notes", "ai")


def seed_sections(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDocumentation = apps.get_model("workflows", "NodeDocumentation")

    empty_sections = {key: "" for key in SECTION_KEYS}

    for doc in NodeDocumentation.objects.all():
        doc.sections = dict(empty_sections)
        doc.tags = []
        doc.version = "1.0"
        doc.save(update_fields=["sections", "tags", "version"])

    documented_types = set(NodeDocumentation.objects.values_list("node_type_id", flat=True))
    for node_type in NodeDefinition.objects.exclude(type__in=documented_types):
        NodeDocumentation.objects.create(
            node_type=node_type, sections=dict(empty_sections), tags=[], version="1.0",
        )


def reverse(apps, schema_editor):
    """Sin reverso real -- el contenido viejo (`description_md`) ya no
    existe para restaurar (se quitó en la migración de esquema previa)."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0059_node_documentation_sections"),
    ]

    operations = [
        migrations.RunPython(seed_sections, reverse),
    ]
