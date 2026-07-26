import json

from django.conf import settings
from django.db import migrations

# `max_distance_pct` (default 5%) en Equal High / Equal Low.
#
# "Liquidez cercana" es criterio explícito de la estrategia (documentation/
# Estrategia Luis.md §4) y hasta ahora no existía en el motor: `equal_high`/
# `equal_low` devuelven TODOS los grupos no mitigados de la ventana de 500
# velas, así que un mínimo igual en 40.000 con el precio en 90.000 puntuaba
# exactamente igual que uno pegado al precio. Como esa señal vale 30 puntos
# -- la de más peso de `documentation/puntuaciones.md` -- estaba encendida
# casi siempre y el Weighted Score no discriminaba.
#
# Filtra SOLO lo que puntúa (`NodeExecutionResult.output`). La lista `groups`
# cruda sigue yendo entera, y es de ahí que `indicator_persistence.py` saca
# las filas de `EqualLevel` que dibuja el gráfico: en el chart se siguen
# viendo todos los niveles, cerca y lejos. Ver
# `workflows/execution/nodes/_shared.py::groups_near_price`.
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
    """Sin reverso: los grafos existentes quedarían con un `max_distance_pct`
    en `config` sin param que lo respalde, y el executor cae a su propio
    default igual (`node.config.get` con fallback). Nada que deshacer."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0052_equal_levels_drop_max_age_bars"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
