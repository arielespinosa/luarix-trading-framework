from django.db import migrations

# `merge` gana un param booleano `include_stale` -- corrige un bug real
# verificado en la revision nodo-a-nodo del grupo Flow Control: el nodo
# combinaba ramas que corrieron en pasadas ANTERIORES (restos de
# `context_data["__cached_outputs__"]`, que se acumula entre pasadas de un
# mismo WorkflowRun, nunca se resetea) como si hubieran llegado en la
# pasada actual, contradiciendo su propio docstring ("ramas que no
# corrieron esta pasada se omiten"). Default `False` = comportamiento
# CORREGIDO (solo ramas de esta pasada, via `NodeExecutionResult.produced_at`
# == `state.pass_time`, ambos nuevos en engine.py/types.py) -- un cambio de
# comportamiento observable deliberado, aprobado explicitamente por el
# usuario por tratarse de un bug demostrado, no una preferencia de estilo.
# `include_stale=True` restaura el comportamiento anterior a proposito para
# quien lo necesite.
NEW_PARAMS = [
    {
        "key": "include_stale",
        "label": "Include Stale Branches",
        "type": "boolean",
        "default": False,
        "hint": "On = also include branches that ran in a PREVIOUS pass, not this one (old behavior). Off = only branches that ran in this exact pass.",
    },
]

OLD_PARAMS = []


def apply_new_params(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="merge").update(params=NEW_PARAMS)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type="merge").update(params=OLD_PARAMS)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0072_stop_workflow_reason_param"),
    ]

    operations = [
        migrations.RunPython(apply_new_params, reverse),
    ]
