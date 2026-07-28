import json

from django.conf import settings
from django.db import migrations

# `market-order` y `limit-order` dejan de decidir dos cosas a espaldas del
# grafo.
#
# `side` -- hasta ahora el lado de la orden era SIEMPRE implícito:
# `resolve_trade_side` mira si algún `entry-condition` disparó en la pasada y,
# si no hay ninguno (el caso de cualquier grafo que no use ese nodo), cae al
# `Strategy.side`, un campo estático que se fijó al crear la estrategia. O
# sea: un Limit Order colgado del puerto `false` de un IF colocaba una compra
# o una venta según un valor que no se ve por ninguna parte del canvas.
# Ahora el nodo puede decirlo: "buy"/"sell". El default "auto" conserva
# exactamente el comportamiento anterior, así que ningún grafo cambia.
#
# `size_pct` -- el tamaño estaba hardcodeado en `FULL_POSITION_PERCENT`
# (0.99): CUALQUIER orden comprometía el 99% del capital de la estrategia,
# sin forma de decir otra cosa. Para probar contra una cuenta real eso es
# justo lo que no se quiere. Default 99 = mismo comportamiento que antes.
#
# Lo que NO se añade acá, y conviene tener presente:
#   · "abrir vs cerrar" (reduce-only) es un concepto de FUTUROS, y el camino
#     de colocación sigue siendo spot puro (`BitunixBroker.place_order` usa
#     `/api/spot/v1/order/place_order`; `OrderRequest` no tiene `reduce_only`).
#     Añadir el parámetro hoy sería decorativo -- el mismo error que dejó a
#     `get-candles` con tres params que su executor no lee.
#   · por lo mismo, el selector spot/futuros del sub-nodo Broker afecta a
#     Balance / Open Orders / Cancel Orders, pero TODAVÍA NO a dónde se
#     colocan las órdenes.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["market-order", "limit-order"]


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
    """Sin reverso: quitar los params dejaría los grafos que ya eligieron un
    lado explícito volviendo en silencio a deducirlo, que es justo lo que
    esto viene a evitar."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0065_orders_symbol_filter_and_cancel"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
