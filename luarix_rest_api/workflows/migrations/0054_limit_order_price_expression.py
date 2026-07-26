import json

from django.conf import settings
from django.db import migrations

# Tres cambios que van juntos porque sirven a lo mismo: poder dejar la orden
# de entrada DENTRO del Order Block, que es lo que la estrategia pide y hasta
# ahora era imposible de expresar en el grafo.
#
# 1. `limit-order.price` pasa de `number` a `expression`. Antes el executor
#    hacía `float(node.config.get("price") or state.tick.close)`: o un número
#    fijo escrito a mano, o el cierre de la vela. El nivel del OB solo se
#    conoce en ejecución, así que la orden acababa SIEMPRE a precio de
#    mercado. Ahora el campo pasa por `resolve_node_template` y acepta
#    `{{ $node["bull_ob"].json.mid }}` y compañía.
#
# 2. `limit-order` gana un puerto `structure` donde enchufar ese Order Block,
#    y su `in` pasa a `any`. El executor cambió a `gate_triggered`, que ignora
#    los tipos de referencia de estructura -- si no, la lista de OBs (no vacía
#    casi siempre) habría disparado la orden por sí sola a través del OR de
#    `_upstream_triggered`.
#
# 3. El puerto `gate` de stop-loss / take-profit / tranche-entry pasa de
#    `signal` a `any`. Un `limit-order` emite `order`, así que encadenar la
#    orden con su SL/TP -- exactamente lo que se quiere -- estaba prohibido
#    por el tipado aunque el motor lo ejecutara sin problema. `any` es el
#    comodín que el catálogo ya usa para los nodos genéricos.
#
# También se declara `mid` en la salida de los Order Blocks: el accessor solo
# devuelve los dos bordes y el punto medio lo calcula ahora el executor
# (`_with_mid` en `workflows/execution/nodes/smc.py`), porque las expresiones
# resuelven claves del output pero no hacen aritmética.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = [
    "limit-order",
    "stop-loss",
    "take-profit",
    "tranche-entry",
    "bullish-ob",
    "bearish-ob",
]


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
        definition.inputs = fields["inputs"]
        definition.outputs = fields["outputs"]
        definition.params = fields["params"]
        definition.save(update_fields=["inputs", "outputs", "params"])


def noop_reverse(apps, schema_editor):
    """Sin reverso: volver a `price: number` dejaría los grafos que ya usan una
    expresión con un valor que el formulario no sabe editar, y el executor
    seguiría resolviéndolo igual. Nada que ganar."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0053_equal_levels_max_distance_pct"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
