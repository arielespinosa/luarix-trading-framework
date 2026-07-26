import json

from django.conf import settings
from django.db import migrations

# Arrastre de la 0050. Su primera versión añadía `max_age_bars` a los SIETE
# detectores, Order Blocks incluidos; luego se corrigió (un OB no es un evento
# que caduque sino una zona vigente hasta que el precio la mitiga, así que el
# filtro correcto es `include_mitigated=False`, no la antigüedad) y se quitó
# del fixture y del executor.
#
# Editar la 0050 no bastaba: Django registra las migraciones por nombre en
# `django_migrations`, así que en cualquier entorno donde ya se hubiera
# aplicado la versión vieja, esas dos filas de NodeDefinition se quedaron con
# un param fantasma -- el formulario del nodo mostraba "Max Event Age" y el
# executor de Order Block ya no lo lee. Esta migración las reescribe desde el
# fixture, que es la fuente de verdad.
#
# Es inofensiva si nunca se aplicó la versión vieja: reescribe las mismas dos
# filas con exactamente lo que ya tenían.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["bullish-ob", "bearish-ob"]


def _load_fixture_rows():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        entries = json.load(f)
    return {e["pk"]: e["fields"] for e in entries if e["pk"] in AFFECTED_TYPES}


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    rows = _load_fixture_rows()
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.params = fields["params"]
        definition.save(update_fields=["params"])


def noop_reverse(apps, schema_editor):
    """Sin reverso: el estado previo era justamente el que se está corrigiendo."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0050_detector_max_age_bars"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
