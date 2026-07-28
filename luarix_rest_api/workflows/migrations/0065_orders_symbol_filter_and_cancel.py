import json

from django.conf import settings
from django.db import migrations

# Dos nodos de órdenes que pasan a hablar con el exchange REAL.
#
# `open-orders` ya existía pero leía únicamente `state.broker.state`, o sea
# el PaperBroker de la corrida: con una cuenta de Bitunix conectada devolvía
# siempre una lista vacía, indistinguible de "no tengo órdenes". Ahora
# pregunta al exchange cuando hay un sub-nodo Broker real cableado, y sigue
# leyendo el broker simulado cuando no lo hay (backtest). Gana:
#   · el slot de sub-nodo `broker`, para poder apuntar a otra cuenta que la
#     del trigger;
#   · el parámetro `symbol`, vacío = todos los pares;
#   · el campo de salida `source`, que dice de qué cuenta y qué mercado
#     (spot/futuros) salió cada orden.
#
# `cancel-all-orders` estaba en el catálogo como decorativo (`is_executable:
# false`) y ahora tiene executor. Es lo que le faltaba al candado de "no
# abrir otra operación si ya hay una": una entrada límite dejada en un Order
# Block al que el precio no vuelve se quedaba pendiente para siempre y
# bloqueaba la estrategia sin forma de retirarla desde el grafo.
#
# Su `in` pasa de `signal` a `any` y se renombra a `Gate`: la compuerta
# natural es un IF o la propia orden, y ninguno de los dos emite `signal`.
# Mismo criterio que ya se aplicó a stop-loss/take-profit.
#
# Spot o futuros NO es parámetro de estos nodos: sale del `market` del
# sub-nodo de conexión (Bitunix/Binance, ver 0062), igual que en `balance`.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["open-orders", "cancel-all-orders"]


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        rows = {e["pk"]: e["fields"] for e in json.load(f) if e["pk"] in AFFECTED_TYPES}
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.description = fields["description"]
        definition.inputs = fields["inputs"]
        definition.outputs = fields["outputs"]
        definition.params = fields["params"]
        definition.is_executable = fields["is_executable"]
        definition.save(update_fields=["description", "inputs", "outputs", "params", "is_executable"])


def reverse(apps, schema_editor):
    """Sin reverso: quitar los puertos rompería las aristas de cualquier
    grafo que ya los use, y devolver `cancel-all-orders` a no ejecutable
    dejaría el nodo colgado."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0064_node_output_fields_operations"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
