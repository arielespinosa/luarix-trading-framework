# IPDA no es un atributo especial de Strategy -- es una instancia de Strategy
# como cualquier otra. El contexto macro/fractal se configura ahora en el
# propio nodo del grafo (ver workflows/execution/nodes/risk.py::
# FractalKillSwitchExecutor + workflows/migrations/0025_fractal_node_high_low_params.py),
# no como FK hardcodeada acá.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("strategies", "0006_fase2_fractal_to_indicators"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="strategy",
            name="fractal",
        ),
    ]
