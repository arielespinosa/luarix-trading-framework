from django.db import migrations

# BOS/CHOCH/MSS are classic SMC/ICT terminology -- they were originally filed
# under "market-structure" alongside generic technical-structure concepts
# (Swing High/Low, HH/HL/LH/LL, Trend/Range/Consolidation/Expansion), but
# read more naturally next to Equal High/Low, Order Blocks, FVG, etc. under
# "smart-money". Pure recategorization: no type/port/executor change.
TYPES = ["bos", "choch", "mss"]


def recategorize_to_smart_money(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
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
