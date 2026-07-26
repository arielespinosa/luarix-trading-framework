import json

from django.conf import settings
from django.db import migrations

# Segundo arrastre de la 0050, por el mismo motivo que la 0051 y con el mismo
# razonamiento: `max_age_bars` solo tiene sentido en detectores de EVENTOS.
#
# Un nivel de máximos/mínimos iguales no es un evento que caduque: es liquidez
# que sigue posada ahí hasta que alguien la barre. De hecho, cuanto más
# antiguo sin barrer, MÁS liquidez acumulada y más relevante -- filtrarlo por
# antigüedad trabajaba justo en contra de la estrategia. Lo que sí lo invalida
# es la mitigación, y eso ya estaba resuelto antes de tocar nada:
# `_equal_side` descarta los grupos con `mitigated=True` cuando
# `include_mitigated=False` (su default, el que usa el executor), y
# `_is_mitigated_after` marca como mitigado el nivel que algún cierre
# posterior perforó.
#
# Queda entonces la separación limpia:
#   · eventos (divergencias, liquidity sweep) -> `max_age_bars`
#   · zonas/niveles (order blocks, equal high/low) -> `include_mitigated=False`
#
# Inofensiva si nunca se aplicó la 0050 original: reescribe esas dos filas con
# lo que ya tenían.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["equal-high", "equal-low"]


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
        ("workflows", "0051_order_block_drop_max_age_bars"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
