from django.db import migrations

# Weighted Score -- revisión nodo-a-nodo del grupo Strategy. Hallazgo más
# severo de toda la revisión: `NodeDefinition.params` estaba VACÍO, pero el
# executor ya leía `node.config[f"weight_{port}"]` por cada puerto conectado
# -- sin un solo param declarado, nadie podía nunca ponerle un peso distinto
# de 0 desde el panel (el nodo daba SIEMPRE 0.0). La única estrategia real
# que lo usa (IPDAFractals, ver documentation/ipda-strategy-graph.js del
# frontend) le puso los pesos escribiendo `weight_a`/`weight_b`/... directo
# en el config vía script, esquivando la UI por completo.
#
# `type: "port-weights"` es un tipo de param NUEVO (no existía en el
# catálogo): el frontend, al verlo, renderiza un campo numérico POR CADA
# puerto que el nodo tenga EN ESE MOMENTO (los 6 base -- a/b/c/d/e/f -- más
# cualquiera agregado con el botón "+", que se nombra "in7"/"in8"/... no con
# letras). Se eligió esto en vez de una lista fija de 6 params porque un
# puerto agregado dinámicamente igual necesita su propio peso configurable
# -- decisión explícita del usuario tras notar el hueco. El executor no
# cambia: ya leía `weight_<port_id>` de forma genérica para cualquier
# nombre de puerto, así que esto no rompe la config cruda de IPDAFractals.
TARGET_TYPE = "weighted-score"

WEIGHTS_PARAM = {
    # "default" no se usa funcionalmente (este param no tiene un solo valor
    # propio, escribe una clave "weight_<port>" por cada puerto) -- se pone
    # igual por consistencia estructural con el resto del catálogo.
    "key": "weights", "type": "port-weights", "label": "Weights", "default": "",
    "hint": "Cuánto suma cada entrada conectada cuando dispara. Un puerto sin conectar no aporta, "
            "tenga o no un peso puesto.",
}


def forwards(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk=TARGET_TYPE).first()
    if node is None:
        return
    params = node.params
    if not any(p.get("key") == "weights" for p in params):
        params = params + [WEIGHTS_PARAM]
    node.params = params
    node.save(update_fields=["params"])


def backwards(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    node = NodeDefinition.objects.filter(pk=TARGET_TYPE).first()
    if node is None:
        return
    node.params = [p for p in node.params if p.get("key") != "weights"]
    node.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0087_liquidity_sweep_params"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
