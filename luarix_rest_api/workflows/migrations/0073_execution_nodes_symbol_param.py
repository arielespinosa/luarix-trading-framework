import json

from django.conf import settings
from django.db import migrations

# Los nodos de ejecución que hablan con el broker recuperan un parámetro
# `symbol`, esta vez OPCIONAL: vacío = el par de la estrategia.
#
# Historia de las tres versiones, porque este archivo revierte a la anterior
# y conviene que se entienda por qué no es un ida y vuelta:
#
#   0065 -- `open-orders`/`cancel-all-orders` ganan `symbol`, vacío = TODOS
#           los pares. Problema: en el spot de Bitunix "todos" no existe (su
#           endpoint de pendientes exige símbolo), así que el nodo fallaba
#           justo en el caso por defecto.
#   0067 -- se lo quita: los nodos leen `strategy.symbol_id` a secas. Arregla
#           lo de Bitunix y la duplicación, pero se lleva por delante la
#           flexibilidad -- un grafo no puede mirar/cancelar/cubrir en otro
#           par, ni siquiera cuando eso es exactamente lo que quiere.
#   0073 -- esta. El campo vuelve, pero VACÍO significa "el de la estrategia",
#           no "todos". Con eso: el caso por defecto no requiere escribir nada
#           ni mantener nada sincronizado a mano (el reproche de 0067), el par
#           nunca queda indefinido (el reproche a Bitunix), y el que necesita
#           otro par lo escribe (lo que faltaba). Mismo patrón que 0068 ya
#           aplicó al `symbol` de `get-candles`.
#
# Se extiende además a los nodos que colocan (`market-order`, `limit-order`,
# `tranche-entry`) y a `open-positions`, que antes ni siquiera filtraban: con
# órdenes capaces de ir a otro par, "¿tengo posición abierta?" tenía que poder
# preguntarse por par.
#
# `balance` NO entra: su eje es el activo (`asset`), no el par, y ya lo tiene.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = [
    "market-order",
    "limit-order",
    "tranche-entry",
    "open-orders",
    "open-positions",
    "cancel-all-orders",
]


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        rows = {e["pk"]: e["fields"] for e in json.load(f) if e["pk"] in AFFECTED_TYPES}
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.params = fields["params"]
        definition.outputs = fields["outputs"]
        definition.save(update_fields=["params", "outputs"])


def reverse(apps, schema_editor):
    """Quita el parámetro de vuelta, dejando los nodos como los dejó 0067.

    Es seguro (a diferencia del reverso de 0067, que no existía): un nodo con
    `symbol` guardado en su `config` no rompe nada al perder el parámetro del
    catálogo -- `resolve_symbol` seguiría leyéndolo si el código volviera, y
    el código de 0067 lo ignora. Solo deja de poder editarse en el panel."""
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        definition.params = [p for p in definition.params if p.get("key") != "symbol"]
        definition.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0072_stop_workflow_reason_param"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
