from django.db import migrations

# Mismo contenido que `lib/settings-data.ts::plans` en el frontend -- ahora
# el backend es la fuente de verdad, el frontend se conecta a esto.
PLANS = [
    {
        "id": "free",
        "name": "Free",
        "price_cents": 0,
        "cadence": "/mo",
        "highlights": ["Basic strategy builder", "Limited backtesting", "Paper trading"],
    },
    {
        "id": "starter",
        "name": "Starter",
        "price_cents": 2900,
        "cadence": "/mo",
        "highlights": ["More concurrent strategies", "Advanced backtesting", "Real broker connections"],
    },
    {
        "id": "professional",
        "name": "Professional",
        "price_cents": 7900,
        "cadence": "/mo",
        "highlights": ["Unlimited strategies", "Priority cloud execution", "Copy Trading as a creator"],
    },
    {
        "id": "business",
        "name": "Business",
        "price_cents": 24900,
        "cadence": "/mo",
        "highlights": ["Team workspaces", "Centralized billing", "Audit log"],
    },
    {
        "id": "enterprise",
        "name": "Enterprise",
        "price_cents": None,
        "cadence": "",
        "highlights": ["Dedicated infrastructure", "On-premise / hybrid", "Custom SLA"],
    },
]


def seed_plans(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for data in PLANS:
        Plan.objects.update_or_create(id=data["id"], defaults=data)


def remove_plans(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    Plan.objects.filter(id__in=[p["id"] for p in PLANS]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_plans, remove_plans),
    ]
