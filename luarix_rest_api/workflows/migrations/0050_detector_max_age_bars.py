import json

from django.conf import settings
from django.db import migrations

# Dos cambios de catálogo que van juntos porque el segundo no tiene sentido
# sin el primero (mismo patrón de recarga desde fixture que 0022/0039):
#
# 1. `max_age_bars` (default 10) en los detectores de EVENTOS. Todos calculan
#    sobre la ventana completa que carga el motor -- 500 velas por defecto,
#    ver `marketdata.services.get_recent_history` -- y devolvían TODOS los
#    eventos encontrados en ese año y pico de historia: en diario, 18
#    divergencias alcistas y 25 bajistas en una corrida real. Ahora la salida
#    solo lleva los de las últimas N velas. Se filtra la SALIDA, no la ventana
#    de cálculo: la detección necesita las 500 velas para encontrar pivotes
#    fiables. Ver `workflows/execution/nodes/_shared.py::recent_cutoff`.
#
#    Los Order Blocks quedan DELIBERADAMENTE fuera: un OB no es un evento que
#    caduca sino una zona vigente hasta que el precio la mitiga, así que
#    "¿se formó hace poco?" es la pregunta equivocada -- descartaría zonas
#    perfectamente operables por antiguas. Para ellos el filtro correcto ya
#    estaba puesto: `include_mitigated=False`, el default del accessor.
#
# 2. Los seis puertos de entrada de `weighted-score` pasan de `signal` a `any`.
#    Los detectores emiten `structure` y el canvas bloqueaba la conexión
#    ("'Bearish Divergence' (structure) no puede conectarse a 'Weighted Score'
#    (signal)") aunque el motor la ejecutaba igual -- el tipado solo se valida
#    al dibujar a mano, `_input_values` recorre los edges tal cual. Con la
#    salida ya filtrada por (1), sumar por "hay evento vigente" es correcto,
#    así que la barandilla sobraba. `any` es el comodín que el propio catálogo
#    ya usa para los nodos genéricos, y es preferible a mentir sobre el tipo
#    de salida de los detectores.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"

EVENT_DETECTOR_TYPES = [
    "bullish-divergence",
    "bearish-divergence",
    "equal-high",
    "equal-low",
    "liquidity-sweep",
]
AFFECTED_TYPES = EVENT_DETECTOR_TYPES + ["weighted-score"]

# NOTA: una versión anterior de este archivo incluía además `bullish-ob` y
# `bearish-ob`, y quien la aplicó ANTES de la corrección tiene esas dos filas
# con un `max_age_bars` que ya no existe en el fixture. Editar esta migración
# no lo arregla -- Django la registra por nombre y no la vuelve a correr. De
# eso se encarga la 0051, que reescribe solo esas dos filas.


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
        definition.inputs = fields["inputs"]
        definition.save(update_fields=["params", "inputs"])


def noop_reverse(apps, schema_editor):
    """Sin reverso: revertir dejaría los grafos existentes con un
    `max_age_bars` en `config` que ningún param del catálogo respalda, y los
    executors caerían al default de todos modos (`node.config.get` con
    fallback). Nada que deshacer que valga el riesgo."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0049_independent_orders_trade_model"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, noop_reverse),
    ]
