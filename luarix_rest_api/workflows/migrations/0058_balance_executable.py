import json

from django.conf import settings
from django.db import migrations

# El nodo `balance` deja de ser decorativo (`is_executable: False`, o sea
# "preview" en el builder) y pasa a tener executor real -- `BalanceExecutor`
# en workflows/execution/nodes/execution.py.
#
# Gana dos puertos de entrada, cada uno por un motivo distinto:
#
#   `in` (any)      -- alcanzabilidad. El motor solo ejecuta el sub-grafo
#                      alcanzable desde el trigger de la pasada
#                      (`engine.py`, `reachable_from`), así que sin una
#                      arista de entrada el nodo no corre nunca. Mismo
#                      motivo que `open-orders`/`open-positions` en 0055.
#
#   `broker`        -- slot de sub-nodo, idéntico al del On Candle: elige de
#                      QUÉ cuenta leer el saldo. Es opcional: si no se
#                      conecta nada, el executor hereda la cuenta del On
#                      Candle del grafo (el caso normal, evita duplicar el
#                      cable desde el mismo nodo Bitunix), y si tampoco hay,
#                      cae al PaperBroker de la corrida.
#
# La salida sigue siendo `series`, ahora con sus campos declarados
# (`asset`/`amount`/`source`) para que el diálogo del nodo ofrezca los
# tokens arrastrables. `amount` y no `free` a propósito: Bitunix informa el
# saldo disponible y Binance la suma de libre + bloqueado -- "amount" es lo
# único que ambas implementaciones de `AccountDataProvider.get_balance()`
# garantizan.
#
# Los hermanos `equity` / `margin` / `free-margin` siguen sin executor: la
# capa `app/brokers/account_data/` solo expone `get_balance()`, no hay de
# dónde sacar esos tres para un broker real.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["balance"]


def apply_updated_rows(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        rows = {e["pk"]: e["fields"] for e in json.load(f) if e["pk"] in AFFECTED_TYPES}
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        fields = rows.get(definition.type)
        if fields is None:
            continue
        definition.inputs = fields["inputs"]
        definition.outputs = fields["outputs"]
        definition.params = fields["params"]
        definition.is_executable = fields["is_executable"]
        definition.save(update_fields=["inputs", "outputs", "params", "is_executable"])


def reverse(apps, schema_editor):
    """Sin reverso: volver a `is_executable: False` dejaría el nodo colgado
    en cualquier grafo que ya lo esté usando, y quitarle los puertos rompería
    sus aristas."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0057_order_nodes_chart_slot"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
