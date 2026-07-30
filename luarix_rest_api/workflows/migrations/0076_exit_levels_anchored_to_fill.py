import json

from django.conf import settings
from django.db import migrations

# `stop-loss` / `take-profit` dejan de calcular un precio durante la pasada y
# pasan a guardar la RECETA; el precio se resuelve en el instante del fill con
# el precio real de entrada (ver `workflows/execution/exit_levels.py`).
#
# Del catálogo solo cambian dos cosas, las dos de honestidad:
#
# 1. `take-profit` gana la opción "BB50 target". Ya estaba implementada en el
#    código (y es el default de `tranche-entry`), pero el panel no la ofrecía:
#    no había forma de elegirla a mano.
#
# 2. Hints en `type`/`value`/`atrMultiplier` que dicen que el nivel se ancla
#    al precio de ENTRADA, no al cierre de la vela. Sin esto el panel sigue
#    sugiriendo la lectura equivocada -- la misma que hizo que un stop-loss
#    de un largo acabara por encima de la entrada.
#
# Lo que NO hace falta migrar: las opciones `structure-atr` (guion) que el
# panel ya guardaba y el código viejo no reconocía. `exit_levels.normalize_kind`
# las acepta ahora junto con `structure_atr`, así que los grafos guardados
# empiezan a comportarse como su usuario pidió sin tocarles el `config`.
#
# Tampoco hace falta migrar `context_data`: `resolve_exit_level` acepta un
# float pelado (el formato viejo) y lo devuelve tal cual, así que un run vivo
# con una entrada ya colocada sigue funcionando mientras se despliega.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
AFFECTED_TYPES = ["stop-loss", "take-profit"]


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
    """Quita la opción BB50 y los hints. No toca ningún `config` guardado --
    un nodo que ya tuviera `type="bb50_target"` conserva su valor y el
    ejecutor lo sigue entendiendo; solo deja de poder elegirse en el panel."""
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    for definition in NodeDefinition.objects.filter(type__in=AFFECTED_TYPES):
        for param in definition.params:
            param.pop("hint", None)
            if definition.type == "take-profit" and param.get("key") == "type":
                param["options"] = [o for o in param.get("options", []) if o["value"] != "bb50_target"]
        definition.save(update_fields=["params"])


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0075_context_variables_structures_params"),
    ]

    operations = [
        migrations.RunPython(apply_updated_rows, reverse),
    ]
