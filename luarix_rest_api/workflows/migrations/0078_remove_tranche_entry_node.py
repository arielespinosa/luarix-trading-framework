from django.db import migrations

# Se retira el nodo "Tranche Entry" del catálogo. Decisión explícita del
# usuario: era un nodo demasiado atado a UNA estrategia concreta (los tramos
# 30/40/30 sobre un Order Block de docs/Estrategia Luis.md) y hacía dentro de
# sí mismo lo que el grafo ya sabe expresar con piezas generales -- tres
# `limit-order` con su precio por expresión, cada uno con su stop-loss y su
# take-profit. Lo mismo, pero visible y editable en el lienzo.
#
# Además arrastraba dos limitaciones que ya no tenía sentido mantener:
#   · colocaba SIEMPRE contra el simulador (`state.broker`), incluso con una
#     cuenta real cableada, porque su ciclo de vida dependía del OCO del
#     PaperBroker;
#   · su cancelación de "tramos hermanos" solo retiraba las entradas que
#     seguían PENDIENTES, así que los tramos ya llenados se quedaban corriendo
#     por su cuenta -- justo lo contrario de "el primero que cierre, cierra
#     todo".
#
# `WorkflowNode.type` es `ForeignKey(..., on_delete=PROTECT)`, así que primero
# hay que borrar los nodos que referencien el tipo y sólo después la fila del
# catálogo -- mismo orden que 0054_chart_helper_unification.
#
# SIN REVERSO: recrear la fila del catálogo es fácil, pero los nodos borrados
# de los grafos de los usuarios no vuelven, y devolver un tipo sin executor
# (ya se quitó `TrancheEntryExecutor`) dejaría nodos que el motor no sabe
# ejecutar. Si hiciera falta volver atrás, es un cambio nuevo, no un reverso.
TYPE_ID = "tranche-entry"


def remove_tranche_entry(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    WorkflowNode = apps.get_model("workflows", "WorkflowNode")

    # Las aristas se van solas: `WorkflowEdge.source_node`/`target_node` son
    # CASCADE (workflows/models/edge.py). `Trade.entry_node` es SET_NULL, así
    # que el historial de operaciones cerradas se conserva y solo pierde el
    # puntero al nodo que las originó.
    WorkflowNode.objects.filter(type_id=TYPE_ID).delete()
    NodeDefinition.objects.filter(pk=TYPE_ID).delete()


def noop_reverse(apps, schema_editor):
    """Ver la nota de cabecera: no hay reverso posible que devuelva los grafos
    a su estado anterior, y devolver el tipo sin executor sería peor que no
    tenerlo."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0077_merge_20260729_1832"),
    ]

    operations = [
        migrations.RunPython(remove_tranche_entry, noop_reverse),
    ]
