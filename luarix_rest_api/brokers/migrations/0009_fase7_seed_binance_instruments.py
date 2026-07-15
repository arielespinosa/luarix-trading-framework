import json

from django.conf import settings
from django.db import migrations

# Mismo archivo estático que ya usa fastapi_server/catalog/binance_data.py --
# 1000 simbolos reales de Binance (max 12 caracteres, cabe en
# Instrument.symbol CharField(max_length=20)) + 16 intervalos (no usados acá,
# ver core.choices.TimeframeChoices, que ya cubre el mismo set).
BINANCE_DATA_PATH = settings.BASE_DIR.parent / "fastapi_server" / "utils" / "data" / "binance.json"


def seed_binance_instruments(apps, schema_editor):
    Instrument = apps.get_model("core", "Instrument")
    Broker = apps.get_model("brokers", "Broker")

    binance = Broker.objects.filter(pk="BINANCE").first()
    if binance is None:
        return  # BD sin el catalogo de brokers sembrado (Fase 1a) -- no-op

    with open(BINANCE_DATA_PATH, encoding="utf-8") as f:
        data = json.load(f)

    existing = set(Instrument.objects.values_list("symbol", flat=True))
    new_symbols = [s for s in data["symbols"] if s not in existing]
    Instrument.objects.bulk_create(
        [Instrument(symbol=s) for s in new_symbols], ignore_conflicts=True
    )

    instruments = Instrument.objects.filter(symbol__in=data["symbols"])
    binance.instruments.add(*instruments)


def unseed_binance_instruments(apps, schema_editor):
    Broker = apps.get_model("brokers", "Broker")
    binance = Broker.objects.filter(pk="BINANCE").first()
    if binance is not None:
        binance.instruments.clear()


class Migration(migrations.Migration):

    dependencies = [
        ("brokers", "0008_fase7_broker_instruments_m2m"),
    ]

    operations = [
        migrations.RunPython(seed_binance_instruments, unseed_binance_instruments),
    ]
