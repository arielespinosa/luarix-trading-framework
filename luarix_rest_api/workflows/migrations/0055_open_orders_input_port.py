import json

from django.conf import settings
from django.db import migrations

# `open-orders` y `open-positions` ganan un puerto de entrada `any`.
#
# El puerto no se LEE: ambos executors ignoran sus entradas por completo y
# consultan `state.broker.state` directo (ver `OpenOrdersExecutor` /
# `OpenPositionsExecutor` en workflows/execution/nodes/execution.py). Existe
# por una razón puramente topológica: el motor solo ejecuta el sub-grafo
# alcanzable desde el trigger de la pasada (`engine.py`, `reachable_from`),
# así que un nodo sin NINGUNA arista de entrada nunca llegaba a correr. Sin
# esto no había forma de preguntar "¿ya tengo una orden puesta?" dentro del
# grafo -- el nodo se quedaba suelto en el canvas sin ejecutarse jamás.
#
# Con el puerto, el patrón queda: trigger -> open-orders -> IF, y la
# condición se escribe como `{{ $node["open_orders"].json.count }} < 1`
# (`expr_template` expone `count`/`length`/`size` sobre cualquier salida de
# tipo lista). Colgarlo del trigger y no de una rama es deliberado: la
# respuesta debe estar disponible para las DOS ramas (larga y corta).
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["open-orders", "open-positions"]


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        rows = {e["pk"]: e["fields"] for e in json.load(f) if e["pk"] in AFFECTED_TYPES}
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.inputs = fields["inputs"]
        definition.save(update_fields=["inputs"])


def reverse(apps, schema_editor):
    """Quitar el puerto dejaría huérfanas las aristas que lo usen (el grafo
    IPDA ya cuelga los dos nodos del trigger por ahí), y con ellas rotas el
    nodo volvería a no ejecutarse nunca. Sin reverso."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0054_limit_order_price_expression"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
