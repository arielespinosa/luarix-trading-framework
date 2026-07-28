import json

from django.conf import settings
from django.db import migrations

# `open-orders` y `cancel-all-orders` pierden el parámetro `symbol` que
# 0065 les había añadido: sobraba.
#
# Una estrategia opera UN símbolo. Ver o cancelar las órdenes de otro par no
# significa nada dentro de su grafo -- estar en BTCUSDT y mirar las órdenes
# de ETHUSDT no responde a ninguna pregunta que el grafo se haga. Y obligaba
# a repetir el par en cada nodo y a mantenerlo sincronizado a mano con la
# estrategia, que es justo el tipo de duplicación que acaba desincronizada.
#
# Ahora los dos nodos usan `strategy.symbol_id`. Efecto lateral bienvenido:
# desaparece la asimetría del spot de Bitunix, cuyo endpoint de pendientes
# EXIGE un símbolo y obligaba a que el nodo fallara cuando el campo estaba
# vacío. Ahora siempre lo hay.
#
# `balance` conserva su `asset` porque ahí sí tiene sentido: una cuenta
# tiene saldos en varias monedas a la vez, y cuál mirar es una elección real.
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
        definition.params = fields["params"]
        definition.save(update_fields=["params"])


def reverse(apps, schema_editor):
    """Sin reverso: devolver el parámetro dejaría los nodos existentes con el
    campo vacío, que en el spot de Bitunix significa fallar."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0066_order_side_and_size_params"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
