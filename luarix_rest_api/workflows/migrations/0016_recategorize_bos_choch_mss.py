import json

from django.conf import settings
from django.db import migrations

# BOS/CHOCH/MSS are classic SMC/ICT terminology -- they were originally filed
# under "market-structure" alongside generic technical-structure concepts
# (Swing High/Low, HH/HL/LH/LL, Trend/Range/Consolidation/Expansion), but
# read more naturally next to Equal High/Low, Order Blocks, FVG, etc. under
# "smart-money". Pure recategorization: no type/port/executor change.
TYPES = ["bos", "choch", "mss"]
CATEGORIES_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"


def recategorize_to_smart_money(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")

    # `NodeCategory` no se siembra completo vía migraciones (loaddata manual
    # fuera de este historial) -- asegurar que "smart-money" exista antes de
    # apuntarle un FK, mismo patrón ya establecido en 0015_broker_subnode.py,
    # necesario para que `migrate` desde cero (recrear la BD de test) no
    # rompa acá por una categoría que se asumía ya presente.
    with open(CATEGORIES_FIXTURE_PATH, encoding="utf-8") as f:
        categories_by_pk = {e["pk"]: e["fields"] for e in json.load(f)}
    smart_money_fields = categories_by_pk["smart-money"]
    NodeCategory.objects.get_or_create(
        pk="smart-money",
        defaults={
            "label": smart_money_fields["label"],
            "icon": smart_money_fields["icon"],
            "color_var": smart_money_fields["color_var"],
        },
    )

    NodeDefinition.objects.filter(pk__in=TYPES).update(category_id="smart-money")


def revert_to_market_structure(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk__in=TYPES).update(category_id="market-structure")


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0015_broker_subnode"),
    ]

    operations = [
        migrations.RunPython(recategorize_to_smart_money, revert_to_market_structure),
    ]
